const uploadForm = document.getElementById("uploadForm");
const receiptInput = document.getElementById("receiptInput");

const cameraModal = document.getElementById("cameraModal");
const cameraPreview = document.getElementById("cameraPreview");

const openCameraButton = document.getElementById("openCamera");
const closeCameraButton = document.getElementById("closeCamera");
const cancelCameraButton = document.getElementById("cancelCamera");
const captureButton = document.getElementById("captureReceipt");

const cameraMessage = document.getElementById("cameraMessage");

let cameraStream = null;

async function openCamera() {
  if (!navigator.mediaDevices?.getUserMedia) {
    alert(
      "Camera access is unavailable. Use HTTPS or localhost and a supported browser.",
    );
    return;
  }

  cameraModal.showModal();
  cameraMessage.textContent = "Requesting camera permission...";
  captureButton.disabled = true;

  try {
    cameraStream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {
        facingMode: { ideal: "environment" },
        width: { ideal: 1920 },
        height: { ideal: 1080 },
      },
    });

    cameraPreview.srcObject = cameraStream;
    await cameraPreview.play();

    captureButton.disabled = false;
    cameraMessage.textContent =
      "Camera ready. Align your receipt and capture it.";
  } catch (error) {
    console.error("Camera error:", error);

    cameraMessage.textContent =
      "Unable to access camera. Please allow camera permission or use Upload receipt.";

    stopCamera();
  }
}

function stopCamera() {
  if (cameraStream) {
    cameraStream.getTracks().forEach((track) => track.stop());
    cameraStream = null;
  }

  cameraPreview.srcObject = null;
  captureButton.disabled = true;
}

function closeCamera() {
  stopCamera();
  cameraModal.close();
}

async function captureReceipt() {
  if (!cameraPreview.videoWidth || !cameraPreview.videoHeight) {
    cameraMessage.textContent = "Camera is not ready yet.";
    return;
  }

  captureButton.disabled = true;
  cameraMessage.textContent = "Preparing your receipt image...";

  try {
    const canvas = document.createElement("canvas");

    const maxWidth = 2000;
    const scale = Math.min(1, maxWidth / cameraPreview.videoWidth);

    canvas.width = Math.round(cameraPreview.videoWidth * scale);
    canvas.height = Math.round(cameraPreview.videoHeight * scale);

    const context = canvas.getContext("2d");

    context.drawImage(cameraPreview, 0, 0, canvas.width, canvas.height);

    const blob = await new Promise((resolve, reject) => {
      canvas.toBlob(
        (result) => {
          if (result) resolve(result);
          else reject(new Error("Could not capture image."));
        },
        "image/jpeg",
        0.82,
      );
    });

    if (blob.size > 5 * 1024 * 1024) {
      throw new Error("Image is too large. Please try again.");
    }

    const capturedFile = new File([blob], "receipt-scan.jpg", {
      type: "image/jpeg",
    });

    const transfer = new DataTransfer();
    transfer.items.add(capturedFile);

    receiptInput.files = transfer.files;

    stopCamera();
    cameraModal.close();

    uploadForm.requestSubmit();
  } catch (error) {
    console.error("Capture error:", error);
    cameraMessage.textContent = error.message;
    captureButton.disabled = false;
  }
}

openCameraButton.addEventListener("click", openCamera);

closeCameraButton.addEventListener("click", closeCamera);
cancelCameraButton.addEventListener("click", closeCamera);

captureButton.addEventListener("click", captureReceipt);

cameraModal.addEventListener("close", stopCamera);
