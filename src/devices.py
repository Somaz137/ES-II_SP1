"""List the boards and cameras by their stable names, and check or preview a camera for the Rooms page."""
from pathlib import Path
import time

DEV = Path("/dev")
JPEG_QUALITY = 70
FRAME_PAUSE_S = 0.1  # about 10 frames a second is enough to aim a camera


def list_boards(root=DEV):
    """The boards that are plugged in, as /dev/serial/by-id/... paths. A name that can change (ttyACM0) is never listed."""
    return sorted(str(path) for path in (Path(root) / "serial" / "by-id").glob("*"))


def list_cameras(root=DEV):
    """One entry for each camera: its video-index0 device, by-id first, then by-path. index1 is metadata, not a picture."""
    seen, found = set(), []
    for kind in ("by-id", "by-path"):
        for path in sorted((Path(root) / "v4l" / kind).glob("*-video-index0")):
            real = path.resolve()
            if real not in seen:  # by-id and by-path can name the same camera
                seen.add(real)
                found.append(str(path))
    return found


class CameraTools:
    """Real camera access with OpenCV and the person detector. Tests use a fake with the same two calls."""

    def __init__(self, confidence=0.5):
        self.confidence = confidence

    def check(self, camera):
        """Grab one frame and say whether a person is in it. The frame is not kept."""
        import cv2
        from person_detector import PersonDetector

        detector = PersonDetector(self.confidence)
        capture = cv2.VideoCapture(camera)
        try:
            ok, frame = capture.read()
            if not ok or frame is None:
                raise OSError("The camera gave no picture.")
            return bool(detector.detect(frame))
        finally:
            capture.release()

    def frames(self, camera):
        """JPEG frames from the camera until the caller stops. The camera is released when the generator closes."""
        import cv2

        capture = cv2.VideoCapture(camera)
        try:
            while True:
                ok, frame = capture.read()
                if not ok or frame is None:
                    raise OSError("The camera gave no picture.")
                done, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
                if done:
                    yield jpeg.tobytes()  # only in memory; never written to a file
                time.sleep(FRAME_PAUSE_S)
        finally:
            capture.release()
