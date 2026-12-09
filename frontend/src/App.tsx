import { BrowserRouter, NavLink, Navigate, Route, Routes } from 'react-router';
import { AuthProvider, useAuth } from './lib/auth';
import { Login } from './pages/Login';
import { AskPage } from './pages/AskPage';
import { StatsPage } from './pages/StatsPage';

function Shell() {
  const { user, loading, logout } = useAuth();
  if (loading) return <p className="muted center">Loading…</p>;
  if (!user) return <Login />;
  return (
    <div className="shell">
      <header className="app-header">
        <span className="brand">Lumen</span>
        <nav>
          <NavLink to="/" end>Ask</NavLink>
          <NavLink to="/usage">Usage</NavLink>
        </nav>
        <span className="spacer" />
        <span className="muted small">{user.name}</span>
        <button className="link small" onClick={() => void logout()}>Sign out</button>
      </header>
      <Routes>
        <Route path="/" element={<AskPage />} />
        <Route path="/usage" element={<StatsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </div>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Shell />
      </AuthProvider>
    </BrowserRouter>
  );
}
