const live = document.getElementById("live");
const connectButton = document.getElementById("connect");
const disconnectButton = document.getElementById("disconnect");
const fakeMotionButton = document.getElementById("fake-motion");
const metricsOutput = document.getElementById("metrics");
const logOutput = document.getElementById("log");

let pc = null;
let peerId = null;
let activeConnection = null;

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

async function notifyDisconnect(connection) {
  if (!connection || connection.disconnectNotified) {
    return;
  }

  connection.disconnectNotified = true;

  try {
    await fetch(
      `/webrtc/disconnect?peer_id=${encodeURIComponent(connection.peerId)}`,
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

  const currentPeerId = generatePeerId();
  const currentPeer = new RTCPeerConnection({ iceServers: [] });
  const connection = {
    peer: currentPeer,
    peerId: currentPeerId,
    cancelled: false,
    offerSent: false,
    offerInFlight: false,
    offerSettled: false,
    disconnectNotified: false,
  };
  pc = currentPeer;
  peerId = currentPeerId;
  activeConnection = connection;

  try {
    currentPeer.ontrack = (event) => {
      if (activeConnection !== connection) {
        return;
      }
      document.getElementById("live").srcObject = event.streams[0];
    };
    currentPeer.onconnectionstatechange = () => {
      log(`Connection state: ${currentPeer.connectionState}`);
      if (["closed", "disconnected", "failed"].includes(currentPeer.connectionState)) {
        connection.cancelled = true;
        if (connection.offerSent && !connection.offerInFlight) {
          void notifyDisconnect(connection);
        }
      }
    };
    currentPeer.oniceconnectionstatechange = () => {
      log(`ICE connection state: ${currentPeer.iceConnectionState}`);
      if (
        ["closed", "disconnected", "failed"].includes(
          currentPeer.iceConnectionState,
        )
      ) {
        connection.cancelled = true;
        if (connection.offerSent && !connection.offerInFlight) {
          void notifyDisconnect(connection);
        }
      }
    };
    currentPeer.addTransceiver("video", { direction: "recvonly" });
    currentPeer.addTransceiver("audio", { direction: "recvonly" });
    live.muted = false;
    const offer = await currentPeer.createOffer();
    await currentPeer.setLocalDescription(offer);
    await waitForIceGatheringComplete(currentPeer);
    if (activeConnection !== connection) {
      connection.cancelled = true;
      throw new Error("Connect cancelled before offer was sent");
    }

    connection.offerSent = true;
    connection.offerInFlight = true;
    let response;
    try {
      response = await fetch(
        `/webrtc/offer?peer_id=${encodeURIComponent(currentPeerId)}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(currentPeer.localDescription),
        },
      );
    } finally {
      connection.offerInFlight = false;
      connection.offerSettled = true;
    }
    if (activeConnection !== connection) {
      connection.cancelled = true;
    }
    if (!response.ok) {
      const text = await response.text();
      throw new Error(`Offer failed (${response.status}): ${text}`);
    }
    const answer = await response.json();
    if (connection.cancelled || activeConnection !== connection) {
      await notifyDisconnect(connection);
      throw new Error("Connect cancelled after offer response");
    }

    await currentPeer.setRemoteDescription(answer);
    live.muted = false;

    log("WebRTC offer sent; answer applied.");
  } catch (error) {
    log(`Connect failed: ${error}`);
    if (connection.offerSent && connection.offerSettled) {
      await notifyDisconnect(connection);
    }
    if (activeConnection === connection) {
      disconnectLocal(connection);
    } else {
      currentPeer.close();
    }
  }
}

async function disconnect() {
  const connection = activeConnection;
  if (!connection) {
    live.srcObject = null;
    log("Disconnected.");
    return;
  }

  connection.cancelled = true;
  disconnectLocal(connection);
  if (connection.offerSent && !connection.offerInFlight) {
    await notifyDisconnect(connection);
  }
  log("Disconnected.");
}

async function triggerFakeMotion() {
  fakeMotionButton.disabled = true;
  try {
    const response = await fetch("/fake-motion", { method: "POST" });
    const body = await response.json();
    if (!response.ok) {
      throw new Error(
        `Fake motion failed (${response.status}): ${JSON.stringify(body)}`,
      );
    }

    log(
      `Fake motion event started: ${body.event_dir} ` +
        `(${body.pre_roll_segments} pre-roll segments copied)`,
    );
    await pollMetrics();
  } catch (error) {
    log(`Fake motion failed: ${error}`);
  } finally {
    fakeMotionButton.disabled = false;
  }
}

function disconnectLocal(connection) {
  if (activeConnection === connection) {
    activeConnection = null;
    pc = null;
    peerId = null;
  }

  connection.peer.close();
  live.srcObject = null;
}

connectButton.addEventListener("click", () => {
  void connect();
});

disconnectButton.addEventListener("click", () => {
  void disconnect();
});

fakeMotionButton.addEventListener("click", () => {
  void triggerFakeMotion();
});

setInterval(() => {
  void pollMetrics();
}, 1000);
void pollMetrics();
