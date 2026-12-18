const uploadForm = document.getElementById("uploadForm");
const receiptInput = document.getElementById("receiptInput");

const cameraModal = document.getElementById("cameraModal");
const cameraPreview = document.getElementById("cameraPreview");
const detectionCanvas = document.getElementById("detectionCanvas");

const openCameraButton = document.getElementById("openCamera");
const closeCameraButton = document.getElementById("closeCamera");
const cancelCameraButton = document.getElementById("cancelCamera");
const captureButton = document.getElementById("captureReceipt");

const cameraMessage = document.getElementById("cameraMessage");

let cameraStream = null;
let detectionInterval = null;

let stableFrames = 0;
let isCapturing = false;
let lastRectangle = null;

const REQUIRED_STABLE_FRAMES = 15;

// Wait for OpenCV to load
function waitForOpenCV() {
  return new Promise((resolve, reject) => {
    const started = Date.now();

    const check = () => {
      if (window.cv && cv.Mat) {
        resolve();
        return;
      }

      if (Date.now() - started > 15000) {
        reject(new Error("OpenCV failed to load."));
        return;
      }

      setTimeout(check, 100);
    };

    check();
  });
}

// Start camera
async function openCamera() {
  if (!navigator.mediaDevices?.getUserMedia) {
    alert("Please use HTTPS or localhost to access your camera.");
    return;
  }

  cameraModal.showModal();
  cameraMessage.textContent = "Starting camera...";
  captureButton.disabled = true;

  try {
    await waitForOpenCV();

    cameraStream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {
        facingMode: { ideal: "environment" },
        width: { ideal: 1280 },
        height: { ideal: 720 },
      },
    });

    cameraPreview.srcObject = cameraStream;
    await cameraPreview.play();

    captureButton.disabled = false;

    cameraMessage.textContent =
      "Position your receipt inside the camera. Automatic scanning is starting...";

    startDetection();
  } catch (error) {
    console.error(error);

    cameraMessage.textContent = error.message;

    stopCamera();
  }
}

// Stop camera and detection
function stopCamera() {
  if (detectionInterval) {
    clearInterval(detectionInterval);
    detectionInterval = null;
  }

  if (cameraStream) {
    cameraStream.getTracks().forEach((track) => track.stop());
    cameraStream = null;
  }

  cameraPreview.srcObject = null;
  captureButton.disabled = true;

  stableFrames = 0;
  isCapturing = false;
  lastRectangle = null;
}

function closeCamera() {
  stopCamera();
  cameraModal.close();
}

// Draw detection outline
function drawOutline(points) {
  const canvas = detectionCanvas;
  const context = canvas.getContext("2d");

  const width = cameraPreview.videoWidth;
  const height = cameraPreview.videoHeight;

  canvas.width = width;
  canvas.height = height;

  context.clearRect(0, 0, width, height);

  if (!points) return;

  context.strokeStyle = "#22c55e";
  context.lineWidth = 8;

  context.beginPath();
  context.moveTo(points[0].x, points[0].y);

  for (let i = 1; i < points.length; i++) {
    context.lineTo(points[i].x, points[i].y);
  }

  context.closePath();
  context.stroke();
}

// Find receipt-like rectangular contour
function detectReceipt() {
  if (!cameraPreview.videoWidth || isCapturing) return;

  let src, gray, blurred, edges, contours, hierarchy;

  try {
    src = new cv.Mat(
      cameraPreview.videoHeight,
      cameraPreview.videoWidth,
      cv.CV_8UC4,
    );

    gray = new cv.Mat();
    blurred = new cv.Mat();
    edges = new cv.Mat();
    contours = new cv.MatVector();
    hierarchy = new cv.Mat();

    const tempCanvas = document.createElement("canvas");
    tempCanvas.width = cameraPreview.videoWidth;
    tempCanvas.height = cameraPreview.videoHeight;

    const ctx = tempCanvas.getContext("2d", {
      willReadFrequently: true,
    });

    ctx.drawImage(cameraPreview, 0, 0);

    const imageData = ctx.getImageData(
      0,
      0,
      tempCanvas.width,
      tempCanvas.height,
    );

    src.data.set(imageData.data);

    cv.cvtColor(src, gray, cv.COLOR_RGBA2GRAY);
    cv.GaussianBlur(gray, blurred, new cv.Size(5, 5), 0);
    cv.Canny(blurred, edges, 50, 150);

    cv.findContours(
      edges,
      contours,
      hierarchy,
      cv.RETR_EXTERNAL,
      cv.CHAIN_APPROX_SIMPLE,
    );

    let largestArea = 0;
    let bestContour = null;

    for (let i = 0; i < contours.size(); i++) {
      const contour = contours.get(i);
      const area = cv.contourArea(contour);

      const minimumArea =
        cameraPreview.videoWidth * cameraPreview.videoHeight * 0.08;

      if (area < minimumArea) continue;

      const perimeter = cv.arcLength(contour, true);
      const approx = new cv.Mat();

      cv.approxPolyDP(contour, approx, 0.02 * perimeter, true);

      if (approx.rows === 4 && area > largestArea) {
        largestArea = area;

        if (bestContour) bestContour.delete();

        bestContour = approx;
        continue;
      }

      approx.delete();
    }

    if (bestContour) {
      const points = [];

      for (let i = 0; i < 4; i++) {
        points.push({
          x: bestContour.intAt(i, 0),
          y: bestContour.intAt(i, 1),
        });
      }

      processDetection(points);
      bestContour.delete();
    } else {
      processDetection(null);
    }
  } catch (error) {
    console.error("Detection error:", error);
  } finally {
    [src, gray, blurred, edges, contours, hierarchy].forEach((mat) => {
      if (mat) mat.delete();
    });
  }
}

// Check whether detected receipt stays in a similar position
function isStable(points) {
  if (!points || !lastRectangle) {
    lastRectangle = points;
    return false;
  }

  let difference = 0;

  for (let i = 0; i < 4; i++) {
    const dx = points[i].x - lastRectangle[i].x;
    const dy = points[i].y - lastRectangle[i].y;

    difference += Math.sqrt(dx * dx + dy * dy);
  }

  lastRectangle = points;

  return difference < 35;
}

// Process detection result
function processDetection(points) {
  if (!points) {
    stableFrames = 0;
    lastRectangle = null;

    drawOutline(null);

    cameraMessage.textContent = "Looking for a receipt...";

    return;
  }

  drawOutline(points);

  if (isStable(points)) {
    stableFrames++;
  } else {
    stableFrames = 0;
  }

  cameraMessage.textContent = `Receipt detected. Hold still... ${stableFrames}/${REQUIRED_STABLE_FRAMES}`;

  if (stableFrames >= REQUIRED_STABLE_FRAMES) {
    cameraMessage.textContent = "Receipt is stable. Capturing automatically...";

    captureReceiptAutomatically();
  }
}

// Start continuous detection
function startDetection() {
  if (detectionInterval) {
    clearInterval(detectionInterval);
  }

  detectionInterval = setInterval(detectReceipt, 200);
}

// Capture image
async function captureReceiptAutomatically() {
  if (isCapturing) return;

  isCapturing = true;
  captureButton.disabled = true;

  cameraMessage.textContent = "Capturing receipt...";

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
          else reject(new Error("Image capture failed."));
        },
        "image/jpeg",
        0.85,
      );
    });

    if (blob.size > 5 * 1024 * 1024) {
      throw new Error("Image is too large.");
    }

    const file = new File([blob], "receipt-scan.jpg", { type: "image/jpeg" });

    const transfer = new DataTransfer();
    transfer.items.add(file);

    receiptInput.files = transfer.files;

    stopCamera();
    cameraModal.close();

    uploadForm.requestSubmit();
  } catch (error) {
    console.error(error);

    cameraMessage.textContent = error.message;

    isCapturing = false;
    captureButton.disabled = false;
  }
}

// Manual fallback
async function captureReceipt() {
  await captureReceiptAutomatically();
}

// Event listeners
openCameraButton.addEventListener("click", openCamera);

closeCameraButton.addEventListener("click", closeCamera);
cancelCameraButton.addEventListener("click", closeCamera);

captureButton.addEventListener("click", captureReceipt);

cameraModal.addEventListener("close", stopCamera);
