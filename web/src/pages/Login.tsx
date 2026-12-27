import React, { useState } from "react";
import { api } from "../api";
import { ErrorBox } from "../components";

export type AuthStatus = {
  protected: boolean;
  authenticated: boolean;
  username?: string | null;
};

export function LoginPage({ onLoggedIn }: { onLoggedIn: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post("/api/auth/login", { username, password });
      onLoggedIn();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-screen">
      <form className="login-box" onSubmit={submit}>
        <div className="brand-mark">SQX</div>
        <h1>Strategy Lab</h1>
        <p className="muted small">Sign in to use this server.</p>
        <ErrorBox error={error} />
        <label className="login-field">
          <span>Username</span>
          <input autoFocus value={username} autoComplete="username"
            onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label className="login-field">
          <span>Password</span>
          <input type="password" value={password} autoComplete="current-password"
            onChange={(e) => setPassword(e.target.value)} />
        </label>
        <button className="btn primary login-submit" type="submit"
          disabled={busy || !username.trim() || !password}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </div>
  );
}
