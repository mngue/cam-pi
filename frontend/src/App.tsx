import LiveFeed from "./components/LiveFeed";

function App() {
  return (
    <div className="app">
      <header>
        <h1>Cat Cam</h1>
      </header>
      <main>
        <LiveFeed />
      </main>
    </div>
  );
}

export default App;
