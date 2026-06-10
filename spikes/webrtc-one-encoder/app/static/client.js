const live = document.getElementById("live");
const connectButton = document.getElementById("connect");
const disconnectButton = document.getElementById("disconnect");
const fakeMotionButton = document.getElementById("fake-motion");
const metricsOutput = document.getElementById("metrics");
const logOutput = document.getElementById("log");

let pc = null;
let disconnectNotified = true;

function log(message) {
  const timestamp = new Date().toISOString();
  logOutput.textContent += `[${timestamp}] ${message}\n`;
  logOutput.scrollTop = logOutput.scrollHeight;
}

async function pollMetrics() {
  try {
    const response = await fetch("/metrics");
    const metrics = await response.json();
    metricsOutput.textContent = JSON.stringify(metrics, null, 2);
  } catch (error) {
    metricsOutput.textContent = JSON.stringify({ error: String(error) }, null, 2);
  }
}

async function notifyDisconnect() {
  if (disconnectNotified) {
    return;
  }

  disconnectNotified = true;
  try {
    await fetch("/webrtc/disconnect", { method: "POST" });
  } catch (error) {
    log(`Disconnect notification failed: ${error}`);
  }
}

async function connect() {
  if (pc) {
    log("Already connected or connecting.");
    return;
  }

  disconnectNotified = false;
  try {
    pc = new RTCPeerConnection({ iceServers: [] });
    pc.addTransceiver("video", { direction: "recvonly" });
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const response = await fetch("/webrtc/offer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(pc.localDescription),
    });
    if (!response.ok) {
      const text = await response.text();
      throw new Error(`Offer failed (${response.status}): ${text}`);
    }
    const answer = await response.json();
    await pc.setRemoteDescription(answer);
    pc.ontrack = (event) => {
      document.getElementById("live").srcObject = event.streams[0];
    };

    const currentPeer = pc;
    pc.onconnectionstatechange = () => {
      log(`Connection state: ${currentPeer.connectionState}`);
      if (["closed", "disconnected", "failed"].includes(currentPeer.connectionState)) {
        void notifyDisconnect();
      }
    };
    log("WebRTC offer sent; answer applied.");
  } catch (error) {
    log(`Connect failed: ${error}`);
    await disconnect();
  }
}

async function disconnect() {
  const currentPeer = pc;
  pc = null;

  if (currentPeer) {
    currentPeer.close();
  }
  live.srcObject = null;
  await notifyDisconnect();
  log("Disconnected.");
}

connectButton.addEventListener("click", () => {
  void connect();
});

disconnectButton.addEventListener("click", () => {
  void disconnect();
});

fakeMotionButton.addEventListener("click", () => {
  log("Fake motion is not implemented until Task 6.");
});

setInterval(() => {
  void pollMetrics();
}, 1000);
void pollMetrics();
