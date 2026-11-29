import os

from devices import list_boards, list_cameras


def make(root, names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()


def test_device_lists_use_stable_names_index0_only(tmp_path):
    make(tmp_path, ["serial/by-id/usb-Espressif_B-if00", "serial/by-id/usb-Espressif_A-if00",
                    "serial/by-path/pci-0:1-usb-0:1:1.0",  # not a stable id for a board: not listed
                    "v4l/by-id/usb-Cam_One-video-index0", "v4l/by-id/usb-Cam_One-video-index1",
                    "v4l/by-path/pci-0:2-usb-0:2:1.0-video-index0", "v4l/by-path/pci-0:2-usb-0:2:1.0-video-index1",
                    "video0", "ttyACM0"])
    assert list_boards(tmp_path) == [str(tmp_path / "serial/by-id/usb-Espressif_A-if00"),
                                     str(tmp_path / "serial/by-id/usb-Espressif_B-if00")]
    assert list_cameras(tmp_path) == [str(tmp_path / "v4l/by-id/usb-Cam_One-video-index0"),
                                      str(tmp_path / "v4l/by-path/pci-0:2-usb-0:2:1.0-video-index0")]


def test_one_entry_per_camera_when_by_id_and_by_path_point_to_one_device(tmp_path):
    (tmp_path / "v4l/by-id").mkdir(parents=True)
    (tmp_path / "v4l/by-path").mkdir(parents=True)
    (tmp_path / "video0").touch()
    os.symlink(tmp_path / "video0", tmp_path / "v4l/by-id/usb-Cam-video-index0")
    os.symlink(tmp_path / "video0", tmp_path / "v4l/by-path/pci-1-video-index0")
    assert list_cameras(tmp_path) == [str(tmp_path / "v4l/by-id/usb-Cam-video-index0")]


def test_missing_dev_folders_give_empty_lists(tmp_path):
    assert list_boards(tmp_path) == [] and list_cameras(tmp_path) == []
