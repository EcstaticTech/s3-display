"""Tk color chooser for procedural desk-pet scenes."""

from __future__ import annotations

import tkinter as tk
from tkinter import colorchooser

COLOR_ZONES = ("sky", "horizon", "ground", "accent")


def choose_scene_colors(scene: dict) -> dict[str, str] | None:
    colors = scene["colors"]
    root = None
    selected: dict[str, str] = {}
    try:
        root = tk.Tk()
        root.withdraw()
        for zone in COLOR_ZONES:
            initial = colors.get(zone, colors["ground"])
            _, color_hex = colorchooser.askcolor(
                color=initial,
                title=f"Choose {zone} color",
                parent=root,
            )
            if color_hex is None:
                return None
            selected[zone] = color_hex
        return selected
    except tk.TclError as exc:
        raise RuntimeError(f"Could not open the scene color chooser: {exc}") from exc
    finally:
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass
