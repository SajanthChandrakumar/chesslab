import React from "react";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { GameReviewPage } from "./pages/GameReviewPage";
import { GamesPage } from "./pages/GamesPage";
import { JobsPage } from "./pages/JobsPage";
import { OverviewPage } from "./pages/OverviewPage";

export const App: React.FC = () => {
  return (
    <BrowserRouter>
      <div className="app-shell">
        <header className="top-nav">
          <div className="top-nav-inner">
            <NavLink to="/" className="brand-logo">
              <span className="brand-mark">♞</span> ChessLab
            </NavLink>
            <nav className="nav-links" aria-label="Hauptnavigation">
              <NavLink to="/" end className={({ isActive }) => (isActive ? "nav-active" : "")}>
                Overview
              </NavLink>
              <NavLink to="/games" className={({ isActive }) => (isActive ? "nav-active" : "")}>
                Games
              </NavLink>
              <NavLink to="/jobs" className={({ isActive }) => (isActive ? "nav-active" : "")}>
                Analysis Queue
              </NavLink>
            </nav>
            <span className="env-pill">Local · V1</span>
          </div>
        </header>

        <main className="app-main">
          <Routes>
            <Route path="/" element={<OverviewPage />} />
            <Route path="/games" element={<GamesPage />} />
            <Route path="/games/:gameId" element={<GameReviewPage />} />
            <Route path="/jobs" element={<JobsPage />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  );
};

export default App;
