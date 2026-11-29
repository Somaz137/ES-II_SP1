// Rooms page: Check camera (one picture, person or not) and Preview (live, local only, stops by itself).
const list = document.getElementById("camera-list");
const result = document.getElementById("camera-result");
const picture = document.getElementById("camera-preview");
let stopTimer = null;

function stopPreview() {
  clearTimeout(stopTimer);
  if (!picture) return;
  picture.removeAttribute("src");  // closing the connection frees the camera at once
  picture.hidden = true;
}

async function checkCamera(camera) {
  result.textContent = "Checking the camera.";
  const form = new FormData();
  form.append("camera", camera);
  form.append("csrf_token", list.dataset.csrf || "");
  const pin = document.getElementById("check-pin");
  if (pin) form.append("admin_pin", pin.value);
  try {
    const response = await fetch("/rooms/check-camera", {method: "POST", body: form});
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) result.textContent = "Signed out · sign in again";
    else if (!response.ok) result.textContent = data.error || "The camera check did not work. Check the PIN and the camera.";
    else result.textContent = data.person_seen ? "A person is in the picture." : "No person is in the picture.";
  } catch (error) {
    result.textContent = "The camera check did not work.";
  }
}

function startPreview(camera, seconds) {
  stopPreview();
  picture.src = "/rooms/preview?camera=" + encodeURIComponent(camera);
  picture.hidden = false;
  result.textContent = `Live picture for ${seconds} s. It is not saved.`;
  // The server also stops after this time; this ends the picture on the page at the same moment.
  stopTimer = setTimeout(() => { stopPreview(); result.textContent = "The preview stopped."; }, seconds * 1000);
}

if (list) list.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.check) checkCamera(button.dataset.check);
  else if (button.dataset.preview) startPreview(button.dataset.preview, Number(button.dataset.seconds));
});
