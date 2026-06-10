const live = document.getElementById("live");
const connectButton = document.getElementById("connect");
const disconnectButton = document.getElementById("disconnect");
const fakeMotionButton = document.getElementById("fake-motion");
const metricsOutput = document.getElementById("metrics");
const logOutput = document.getElementById("log");

let pc = null;
let peerId = null;
let activeConnection = null;
let connectInFlight = false;

function isPeerTerminalState(peerConnection) {
  return (
    ["closed", "disconnected", "failed"].includes(peerConnection.connectionState) ||
    ["closed", "disconnected", "failed"].includes(
      peerConnection.iceConnectionState,
    )
  );
}

function resetLocalConnection(connection) {
  if (connection && activeConnection === connection) {
    activeConnection = null;
    pc = null;
    peerId = null;
  }
  if (connection) {
    connection.peer.close();
  }
  live.srcObject = null;
}

function log(message) {
  const timestamp = new Date().toISOString();
  logOutput.textContent += `[${timestamp}] ${message}\n`;
  logOutput.scrollTop = logOutput.scrollHeight;
}

let metricsInFlight = false;
let lastMetricsJson = null;

async function pollMetrics() {
  if (metricsInFlight) {
    return;
  }

  metricsInFlight = true;

  try {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    const response = await fetch("/metrics", { signal: controller.signal });
    clearTimeout(timeout);
    const metrics = await response.json();
    lastMetricsJson = JSON.stringify(metrics, null, 2);
    metricsOutput.textContent = lastMetricsJson;
  } catch (error) {
    if (error.name === "AbortError" && lastMetricsJson !== null) {
      return;
    }
    metricsOutput.textContent = JSON.stringify({ error: String(error) }, null, 2);
  } finally {
    metricsInFlight = false;
  }
}

function generatePeerId() {
  if (globalThis.crypto && globalThis.crypto.randomUUID) {
    return globalThis.crypto.randomUUID();
  }
  return `peer-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

const ICE_GATHERING_TIMEOUT_MS = 5000;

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
    }, ICE_GATHERING_TIMEOUT_MS);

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
  if (connectInFlight) {
    log("Connect already in progress.");
    return;
  }

  if (pc && !isPeerTerminalState(pc)) {
    log("Already connected or connecting.");
    return;
  }

  if (pc && activeConnection) {
    resetLocalConnection(activeConnection);
  }

  connectInFlight = true;

  const currentPeerId = generatePeerId();
  // Host candidates only: fast gathering on LAN/Tailscale. Set window.CAT_CAM_ICE_SERVERS
  // before connecting if you need STUN for NAT traversal.
  const currentPeer = new RTCPeerConnection({
    iceServers: globalThis.CAT_CAM_ICE_SERVERS ?? [],
  });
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
      log(`Received ${event.track.kind} track`);
      document.getElementById("live").srcObject = event.streams[0];
    };
    currentPeer.onconnectionstatechange = () => {
      log(`Connection state: ${currentPeer.connectionState}`);
      if (isPeerTerminalState(currentPeer)) {
        connection.cancelled = true;
        if (connection.offerSent && !connection.offerInFlight) {
          void notifyDisconnect(connection);
        }
        if (activeConnection === connection) {
          resetLocalConnection(connection);
        }
      }
    };
    currentPeer.oniceconnectionstatechange = () => {
      log(`ICE connection state: ${currentPeer.iceConnectionState}`);
      if (isPeerTerminalState(currentPeer)) {
        connection.cancelled = true;
        if (connection.offerSent && !connection.offerInFlight) {
          void notifyDisconnect(connection);
        }
        if (activeConnection === connection) {
          resetLocalConnection(connection);
        }
      }
    };
    currentPeer.addTransceiver("video", { direction: "recvonly" });
    currentPeer.addTransceiver("audio", { direction: "recvonly" });
    live.muted = false;
    const offer = await currentPeer.createOffer();
    await currentPeer.setLocalDescription(offer);
    try {
      await waitForIceGatheringComplete(currentPeer);
    } catch (error) {
      if (!currentPeer.localDescription) {
        throw error;
      }
      log(
        `ICE gathering incomplete after ${ICE_GATHERING_TIMEOUT_MS}ms; ` +
          "continuing with partial candidates.",
      );
    }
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

    currentPeer.getTransceivers().forEach((transceiver) => {
      const kind = transceiver.receiver.track?.kind ?? "none";
      log(
        `Transceiver mid=${transceiver.mid ?? "?"} direction=${transceiver.direction} track=${kind}`,
      );
    });

    log("WebRTC offer sent; answer applied.");
  } catch (error) {
    log(`Connect failed: ${error}`);
    if (connection.offerSent && connection.offerSettled) {
      await notifyDisconnect(connection);
    }
    if (activeConnection === connection) {
      resetLocalConnection(connection);
    } else {
      currentPeer.close();
    }
  } finally {
    connectInFlight = false;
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
  resetLocalConnection(connection);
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
