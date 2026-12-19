import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from companion.desk_pet import (
    BACKDROPS_DIRECTORY,
    SCENES_FILE,
    SPRITES_DIRECTORY,
    DeskPetState,
    PetSelection,
    SceneRef,
    render_selected_preview,
    resolve_platformio,
    stage_selected,
    upload_filesystem,
    upload_firmware,
)
from companion.desk_pet_dialog import choose_scene_colors


class DeskPetStateTests(unittest.TestCase):
    def test_selection_and_custom_scene_colors_persist(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_file = Path(temp_dir) / ".companion_pet_state.json"
            state = DeskPetState(
                state_file=state_file,
                sprites_directory=SPRITES_DIRECTORY,
                backdrops_directory=BACKDROPS_DIRECTORY,
                scenes_file=SCENES_FILE,
            )
            state.select_buddy("bot")
            scene_ref = SceneRef("procedural", "green-hills")
            state.select_scene(scene_ref)
            definition = state.current_scene_definition()
            colors = {
                "sky": "#112233",
                "horizon": "#223344",
                "ground": "#334455",
                "accent": "#445566",
            }
            custom_ref = state.save_custom_colors(colors, scene_ref, definition)
            persisted_version = json.loads(
                state_file.read_text(encoding="utf-8")
            )["version"]

            restored = DeskPetState(
                state_file=state_file,
                sprites_directory=SPRITES_DIRECTORY,
                backdrops_directory=BACKDROPS_DIRECTORY,
                scenes_file=SCENES_FILE,
            )

        selection = restored.selection()
        self.assertEqual(selection.buddy, "bot")
        self.assertEqual(selection.scene, SceneRef("custom", "custom-green-hills"))
        self.assertEqual(custom_ref, selection.scene)
        self.assertEqual(
            restored.current_scene_definition()["colors"],
            colors,
        )
        self.assertEqual(persisted_version, 1)

    def test_catalog_includes_procedural_and_legacy_scenes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state = DeskPetState(state_file=Path(temp_dir) / "state.json")
            options = state.available_scenes()

        self.assertIn(SceneRef("procedural", "dusk-solid"), options)
        self.assertIn(SceneRef("backdrop", "beach"), options)


class DeskPetDialogTests(unittest.TestCase):
    def test_color_chooser_returns_all_zone_colors_and_closes_root(self):
        root = mock.Mock()
        chooser_results = [
            ((1, 2, 3), "#010203"),
            ((4, 5, 6), "#040506"),
            ((7, 8, 9), "#070809"),
            ((10, 11, 12), "#0A0B0C"),
        ]
        scene = {
            "colors": {
                "sky": "#112233",
                "horizon": "#223344",
                "ground": "#334455",
                "accent": "#445566",
            }
        }
        with mock.patch(
            "companion.desk_pet_dialog.tk.Tk", return_value=root
        ), mock.patch(
            "companion.desk_pet_dialog.colorchooser.askcolor",
            side_effect=chooser_results,
        ):
            colors = choose_scene_colors(scene)

        self.assertEqual(
            colors,
            {
                "sky": "#010203",
                "horizon": "#040506",
                "ground": "#070809",
                "accent": "#0A0B0C",
            },
        )
        root.destroy.assert_called_once_with()

    def test_cancelled_color_chooser_discards_partial_selection(self):
        root = mock.Mock()
        with mock.patch(
            "companion.desk_pet_dialog.tk.Tk", return_value=root
        ), mock.patch(
            "companion.desk_pet_dialog.colorchooser.askcolor",
            side_effect=[((1, 2, 3), "#010203"), (None, None)],
        ):
            colors = choose_scene_colors(
                {"colors": {"sky": "#112233", "ground": "#334455"}}
            )

        self.assertIsNone(colors)
        root.destroy.assert_called_once_with()


class DeskPetStagingTests(unittest.TestCase):
    def test_preview_renders_procedural_scene_and_never_calls_packer(self):
        selection = PetSelection(
            buddy="bot",
            scene=SceneRef("procedural", "dusk-solid"),
            custom_scene=None,
        )

        def fake_renderer(command, **kwargs):
            self.assertTrue(kwargs["check"])
            output_directory = Path(command[command.index("--out-dir") + 1])
            scene_id = command[command.index("--id") + 1]
            Image.new("RGB", (320, 170), "#123456").save(
                output_directory / f"{scene_id}.png"
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            preview_file = Path(temp_dir) / "companion-preview.png"
            with mock.patch(
                "companion.desk_pet.PREVIEW_FILE", preview_file
            ), mock.patch(
                "companion.desk_pet.subprocess.run",
                side_effect=fake_renderer,
            ) as run:
                rendered = render_selected_preview(selection)

            self.assertEqual(rendered, preview_file)
            self.assertEqual(run.call_count, 1)
            command = run.call_args.args[0]
            self.assertTrue(command[1].endswith("scripts\\render_scene.py"))
            self.assertIn("--pet", command)
            self.assertIn("--scale", command)
            self.assertNotIn("pack_pet.py", " ".join(command))
            with Image.open(preview_file) as image:
                self.assertEqual(image.size, (320, 170))

    def test_procedural_stage_renders_temp_backdrop_then_invokes_packer(self):
        selection = PetSelection(
            buddy="bot",
            scene=SceneRef("procedural", "dusk-solid"),
            custom_scene=None,
        )
        commands = []

        def fake_process(command, **kwargs):
            self.assertTrue(kwargs["check"])
            commands.append(command)
            if command[1].endswith("render_scene.py"):
                output_directory = Path(command[command.index("--out-dir") + 1])
                scene_id = command[command.index("--id") + 1]
                Image.new("RGB", (320, 170), "#123456").save(
                    output_directory / f"{scene_id}.png"
                )
            elif command[1].endswith("pack_pet.py"):
                library = Path(command[command.index("--library") + 1])
                self.assertTrue(
                    (library / "backdrops" / "dusk-solid.png").is_file()
                )
                self.assertTrue(
                    (library / "sprites" / "bot" / "idle_0.png").is_file()
                )
            else:
                self.fail(f"Unexpected subprocess: {command[1]}")

        with mock.patch(
            "companion.desk_pet.subprocess.run",
            side_effect=fake_process,
        ):
            message = stage_selected(selection)

        self.assertEqual(len(commands), 2)
        self.assertTrue(commands[0][1].endswith("scripts\\render_scene.py"))
        self.assertTrue(commands[1][1].endswith("scripts\\pack_pet.py"))
        self.assertIn("--no-title-sync", commands[1])
        self.assertIn("pio run -t uploadfs", message)

    def test_legacy_stage_only_invokes_packer_and_disables_title_sync(self):
        selection = PetSelection(
            buddy="bot",
            scene=SceneRef("backdrop", "beach"),
            custom_scene=None,
        )
        with mock.patch("companion.desk_pet.subprocess.run") as run:
            message = stage_selected(selection)

        self.assertEqual(run.call_count, 1)
        command = run.call_args.args[0]
        self.assertTrue(command[1].endswith("scripts\\pack_pet.py"))
        self.assertIn("--out-dir", command)
        output_index = command.index("--out-dir") + 1
        self.assertEqual(
            Path(command[output_index]),
            Path(__file__).resolve().parents[1] / "data" / "pet",
        )
        self.assertIn("--no-title-sync", command)
        self.assertIn("pio run -t uploadfs", message)

    def test_python_executable_falls_back_to_sys_executable_without_venv(self):
        from companion.desk_pet import _python_executable

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            resolved = _python_executable(root)
            self.assertEqual(resolved, Path(sys.executable))


class PlatformIOActionTests(unittest.TestCase):
    def test_platformio_cli_falls_back_to_user_profile_and_upload_commands(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            fallback = (
                Path(temp_dir)
                / ".platformio"
                / "penv"
                / "Scripts"
                / "platformio.exe"
            )
            fallback.parent.mkdir(parents=True)
            fallback.touch()
            with mock.patch(
                "companion.desk_pet.shutil.which",
                side_effect=[None, None],
            ), mock.patch.dict(os.environ, {"USERPROFILE": temp_dir}):
                self.assertEqual(resolve_platformio(), str(fallback))

            completed = subprocess.CompletedProcess(
                ["platformio"], 0, stdout="", stderr=""
            )
            with mock.patch(
                "companion.desk_pet.subprocess.run",
                return_value=completed,
            ) as run:
                upload_filesystem(
                    port="COM7",
                    platformio_cli="platformio",
                    project_root=Path(temp_dir),
                )
                self.assertEqual(
                    run.call_args.args[0],
                    [
                        "platformio",
                        "run",
                        "-t",
                        "uploadfs",
                        "--upload-port",
                        "COM7",
                    ],
                )
                upload_firmware(
                    platformio_cli="platformio",
                    project_root=Path(temp_dir),
                )
                self.assertEqual(
                    run.call_args.args[0],
                    ["platformio", "run", "-t", "upload"],
                )

    def test_platformio_failure_reports_exit_code_and_output_tail(self):
        output = "\n".join(f"output line {index}" for index in range(1, 8))
        completed = subprocess.CompletedProcess(
            ["platformio"], 2, stdout=output, stderr="final stderr line\n"
        )
        with mock.patch(
            "companion.desk_pet.subprocess.run",
            return_value=completed,
        ):
            with self.assertRaisesRegex(RuntimeError, "Exit 2") as raised:
                upload_filesystem(platformio_cli="platformio")

        self.assertIn("output line 7", str(raised.exception))
        self.assertIn("final stderr line", str(raised.exception))
        self.assertNotIn("output line 1", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
