import { useState } from "react";
import LiveFeed from "./components/LiveFeed";
import RecordingList from "./components/RecordingList";

interface Recording {
  id: string;
  filename: string;
  timestamp: string;
  size: number;
}

function App() {
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(
    null
  );

  return (
    <div className="app">
      <header>
        <h1>Cat Cam</h1>
      </header>
      <main>
        <LiveFeed active={!selectedRecording} />
        <RecordingList onSelect={setSelectedRecording} />
        {selectedRecording && (
          <div className="modal-overlay" onClick={() => setSelectedRecording(null)}>
            <div className="modal" onClick={(e) => e.stopPropagation()}>
              <div className="modal-header">
                <h3>{selectedRecording.timestamp}</h3>
                <button onClick={() => setSelectedRecording(null)}>✕</button>
              </div>
              <video
                src={`/recordings/${selectedRecording.id}`}
                controls
                autoPlay
                className="modal-video"
              />
            </div>
          </div>
        )}
      </main>
    </div>
  );
}

export default App;
