"""Modal USB provisioning form hosted on its own Tk event loop."""

import tkinter as tk
from tkinter import messagebox, ttk

from .serial_worker import SerialWorker


class ProvisionDialog(tk.Tk):
    """Collect and enqueue one USB provisioning command."""

    def __init__(self, serial_worker: SerialWorker) -> None:
        super().__init__()
        self.serial_worker = serial_worker
        self._closed = False

        self.title("Configure Device (USB)...")
        self.resizable(False, False)
        self.geometry("440x230")
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.ssid_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.ota_url_var = tk.StringVar()
        self.kuma_push_var = tk.StringVar()
        self.reboot_var = tk.BooleanVar(value=True)

        fields = (
            ("Wi-Fi SSID", self.ssid_var, None),
            ("Wi-Fi Password", self.password_var, "*"),
            ("OTA Manifest URL", self.ota_url_var, None),
            ("Uptime Kuma Push URL", self.kuma_push_var, None),
        )
        for row, (label, variable, mask) in enumerate(fields):
            ttk.Label(self, text=label).grid(
                row=row,
                column=0,
                padx=(12, 8),
                pady=5,
                sticky="w",
            )
            entry = ttk.Entry(self, textvariable=variable, show=mask or "")
            entry.grid(row=row, column=1, padx=(0, 12), pady=5, sticky="ew")
            if row == 0:
                entry.focus_set()

        self.columnconfigure(1, weight=1)
        ttk.Checkbutton(
            self,
            text="Reboot after save",
            variable=self.reboot_var,
        ).grid(row=4, column=0, columnspan=2, padx=12, pady=(6, 4), sticky="w")

        buttons = ttk.Frame(self)
        buttons.grid(row=5, column=0, columnspan=2, padx=12, pady=(4, 10), sticky="e")
        ttk.Button(buttons, text="Cancel", command=self.close).pack(side="right")
        ttk.Button(buttons, text="Save", command=self.submit).pack(
            side="right",
            padx=(0, 8),
        )

        self.update_idletasks()
        self.grab_set()
        self.serial_worker.set_provisioning_active(True)

    @staticmethod
    def build_payload(
        ssid: str,
        password: str,
        ota_url: str,
        kuma_push: str,
        reboot: bool,
    ) -> dict:
        clean_ssid = ssid.strip()
        clean_ota_url = ota_url.strip()
        clean_kuma_push = kuma_push.strip()

        payload = {"type": "provision", "reboot": bool(reboot)}
        if clean_ssid:
            payload["ssid"] = clean_ssid
            payload["pass"] = password
        elif password:
            raise ValueError("Wi-Fi password requires an SSID")
        if clean_ota_url:
            payload["ota_url"] = clean_ota_url
        if clean_kuma_push:
            payload["kuma_push"] = clean_kuma_push
        if len(payload) == 2:
            raise ValueError("Enter at least one provisioning setting")
        return payload

    def submit(self) -> None:
        password = self.password_var.get()
        try:
            payload = self.build_payload(
                self.ssid_var.get(),
                password,
                self.ota_url_var.get(),
                self.kuma_push_var.get(),
                self.reboot_var.get(),
            )
        except ValueError as exc:
            self.password_var.set("")
            messagebox.showerror("Configure Device", str(exc), parent=self)
            return

        self.enqueue_payload(payload)
        self.close()

    def enqueue_payload(self, payload: dict) -> None:
        try:
            self.serial_worker.enqueue_control(payload)
        finally:
            self.password_var.set("")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.serial_worker.set_provisioning_active(False)
        self.destroy()


def run_provision_dialog(serial_worker: SerialWorker) -> None:
    """Run the modal form on the caller's dedicated UI thread."""
    serial_worker.set_provisioning_active(True)
    dialog = None
    try:
        dialog = ProvisionDialog(serial_worker)
        dialog.mainloop()
    finally:
        serial_worker.set_provisioning_active(False)
        if dialog is not None:
            try:
                dialog.destroy()
            except tk.TclError:
                pass
