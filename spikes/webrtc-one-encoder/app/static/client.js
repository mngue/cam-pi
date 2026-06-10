const live = document.getElementById("live");
const connectButton = document.getElementById("connect");
const disconnectButton = document.getElementById("disconnect");
const fakeMotionButton = document.getElementById("fake-motion");
const metricsOutput = document.getElementById("metrics");
const logOutput = document.getElementById("log");

let pc = null;
let peerId = null;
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

function generatePeerId() {
  if (globalThis.crypto && globalThis.crypto.randomUUID) {
    return globalThis.crypto.randomUUID();
  }
  return `peer-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function waitForIceGatheringComplete(peerConnection) {
  if (peerConnection.iceGatheringState === "complete") {
    return Promise.resolve();
  }

  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => {
      peerConnection.removeEventListener(
        "icegatheringstatechange",
        onIceGatheringStateChange,
      );
      reject(new Error("Timed out waiting for browser ICE gathering to complete"));
    }, 5000);

    function onIceGatheringStateChange() {
      if (peerConnection.iceGatheringState !== "complete") {
        return;
      }

      clearTimeout(timeout);
      peerConnection.removeEventListener(
        "icegatheringstatechange",
        onIceGatheringStateChange,
      );
      resolve();
    }

    peerConnection.addEventListener(
      "icegatheringstatechange",
      onIceGatheringStateChange,
    );
  });
}

async function notifyDisconnect(disconnectPeerId = peerId) {
  if (disconnectNotified) {
    return;
  }

  disconnectNotified = true;
  if (!disconnectPeerId) {
    return;
  }

  try {
    await fetch(
      `/webrtc/disconnect?peer_id=${encodeURIComponent(disconnectPeerId)}`,
      { method: "POST" },
    );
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
  peerId = generatePeerId();
  try {
    pc = new RTCPeerConnection({ iceServers: [] });
    const currentPeer = pc;
    const currentPeerId = peerId;
    pc.ontrack = (event) => {
      document.getElementById("live").srcObject = event.streams[0];
    };
    pc.onconnectionstatechange = () => {
      log(`Connection state: ${currentPeer.connectionState}`);
      if (["closed", "disconnected", "failed"].includes(currentPeer.connectionState)) {
        void notifyDisconnect(currentPeerId);
      }
    };
    pc.oniceconnectionstatechange = () => {
      log(`ICE connection state: ${currentPeer.iceConnectionState}`);
      if (
        ["closed", "disconnected", "failed"].includes(
          currentPeer.iceConnectionState,
        )
      ) {
        void notifyDisconnect(currentPeerId);
      }
    };
    pc.addTransceiver("video", { direction: "recvonly" });
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await waitForIceGatheringComplete(pc);
    const response = await fetch(
      `/webrtc/offer?peer_id=${encodeURIComponent(currentPeerId)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(pc.localDescription),
      },
    );
    if (!response.ok) {
      const text = await response.text();
      throw new Error(`Offer failed (${response.status}): ${text}`);
    }
    const answer = await response.json();
    await pc.setRemoteDescription(answer);

    log("WebRTC offer sent; answer applied.");
  } catch (error) {
    log(`Connect failed: ${error}`);
    await disconnect();
  }
}

async function disconnect() {
  const currentPeer = pc;
  const currentPeerId = peerId;
  pc = null;
  peerId = null;

  if (currentPeer) {
    currentPeer.close();
  }
  live.srcObject = null;
  await notifyDisconnect(currentPeerId);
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
