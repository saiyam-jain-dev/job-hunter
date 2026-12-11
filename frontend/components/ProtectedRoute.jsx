"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { clearAuth, setAuth } from "../lib/auth";
import { json, performRefresh } from "../lib/api";

export default function ProtectedRoute({ children }) {
  const router = useRouter();
  const [checking, setChecking] = useState(true);
  const [authed, setAuthed] = useState(false);

  useEffect(() => {
    let mounted = true;
    (async () => {
      try {
        let data = await json("/api/auth/me");
        if (!mounted) return;
        if (!data?.user) {
          // /me returns 200 {user:null} once the 15-min access token expires,
          // even with a valid refresh cookie. Rotate once and re-probe
          // before deciding the user is signed out.
          try {
            await performRefresh();
            data = await json("/api/auth/me");
            if (!mounted) return;
          } catch {
            /* fall through to signed-out state */
          }
        }
        if (data?.user) {
          setAuth({ user: data.user, authenticated: true });
          setAuthed(true);
        } else {
          clearAuth();
          setAuthed(false);
        }
      } catch {
        if (mounted) {
          clearAuth();
          setAuthed(false);
        }
      } finally {
        if (mounted) setChecking(false);
      }
    })();
    return () => {
      mounted = false;
    };
  }, []);

  useEffect(() => {
    if (!checking && !authed) router.replace("/login");
  }, [checking, authed, router]);

  if (checking) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <div className="rounded-2xl border border-slate-200 bg-white px-6 py-4 shadow-card flex items-center gap-3">
          <span className="h-2.5 w-2.5 rounded-full bg-indigo-600 animate-pulse" />
          <span className="text-sm font-medium text-slate-600">Checking session…</span>
        </div>
      </div>
    );
  }
  if (!authed) return null;
  return <>{children}</>;
}
