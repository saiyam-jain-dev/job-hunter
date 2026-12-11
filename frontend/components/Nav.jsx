"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { clearAuth, getAuth, isAuthenticated, setAuth } from "../lib/auth";
import { json, performRefresh } from "../lib/api";

const LINKS = [
  { name: "Job board", href: "/" },
  { name: "Saved", href: "/saved", badgeKey: "saved_jobs" },
  { name: "Applications", href: "/applications", badgeKey: "applications" },
  { name: "Alerts", href: "/alerts", badgeKey: "unread_notifications" },
  { name: "Resume", href: "/resume" },
];

export default function Nav() {
  const pathname = usePathname();
  const router = useRouter();
  const [authed, setAuthed] = useState(false);
  const [user, setUser] = useState(null);
  const [counts, setCounts] = useState({});
  const [mobileOpen, setMobileOpen] = useState(false);
  const metaInFlightRef = useRef(null);

  const loadMeta = () => {
    // Mount calls loadMeta() directly and again via the jh:auth-change
    // event dispatched by its own setAuth(); collapse concurrent calls.
    if (metaInFlightRef.current) return metaInFlightRef.current;
    let promise;
    promise = json("/api/stats")
      .then((data) => {
        if (data) {
          setCounts({
            saved_jobs: data.saved_jobs || 0,
            applications: data.applications || 0,
            unread_notifications: data.unread_notifications || 0,
          });
        }
      })
      .catch(() => {})
      .finally(() => {
        if (metaInFlightRef.current === promise) metaInFlightRef.current = null;
      });
    metaInFlightRef.current = promise;
    return promise;
  };

  useEffect(() => {
    const cached = getAuth();
    setAuthed(isAuthenticated());
    setUser(cached?.user || null);

    (async () => {
      try {
        let data = await json("/api/auth/me");
        if (!data?.user) {
          // Expired access token + valid refresh cookie also yields
          // {user:null}; rotate once and re-probe before signing out visually.
          try {
            await performRefresh();
            data = await json("/api/auth/me");
          } catch {
            /* fall through */
          }
        }
        if (data?.user) {
          setAuth({ user: data.user, authenticated: true });
          setAuthed(true);
          setUser(data.user);
        } else {
          clearAuth();
          setAuthed(false);
          setUser(null);
        }
      } catch {
        /* keep cached state */
      }
    })();

    loadMeta();

    const onAuthChange = (e) => {
      const nextAuthed = Boolean(e?.detail?.authenticated);
      setAuthed(nextAuthed);
      setUser(e?.detail?.user || null);
      loadMeta();
    };
    const onStatsRefresh = () => loadMeta();

    window.addEventListener("jh:auth-change", onAuthChange);
    window.addEventListener("jh:stats-refresh", onStatsRefresh);
    return () => {
      window.removeEventListener("jh:auth-change", onAuthChange);
      window.removeEventListener("jh:stats-refresh", onStatsRefresh);
    };
  }, []);

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  const handleSignOut = async () => {
    try {
      await fetch("/api/auth/logout", {
        method: "POST",
        credentials: "include",
      });
    } catch {
      /* noop */
    }
    clearAuth();
    setMobileOpen(false);
    router.replace("/login");
  };

  return (
    <header className="sticky top-0 z-40 border-b border-slate-200/90 bg-white/90 backdrop-blur-md">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-4">
        <div className="flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2.5 shrink-0">
            <div className="w-9 h-9 rounded-xl bg-indigo-600 flex items-center justify-center text-white font-bold text-sm tracking-tight shadow-sm">
              JH
            </div>
            <span className="font-bold text-lg tracking-tight text-slate-900">
              JobHunter
            </span>
          </Link>

          <nav className="hidden md:flex items-center gap-1" aria-label="Main navigation">
            {LINKS.map((link) => {
              const isActive =
                link.href === "/" ? pathname === "/" : pathname?.startsWith(link.href);
              const badge = link.badgeKey ? counts[link.badgeKey] : 0;
              return (
                <Link
                  key={link.name}
                  href={link.href} aria-current={isActive ? "page" : undefined}
                  className={`inline-flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                    isActive
                      ? "bg-indigo-50 text-indigo-700"
                      : "text-slate-600 hover:text-slate-900 hover:bg-slate-100"
                  }`}
                >
                  <span>{link.name}</span>
                  {badge > 0 && (
                    <span
                      className={`rounded-full px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${
                        isActive
                          ? "bg-indigo-100 text-indigo-700"
                          : "bg-slate-100 text-slate-600"
                      }`}
                    >
                      {badge}
                    </span>
                  )}
                </Link>
              );
            })}
          </nav>
        </div>

        <div className="hidden md:flex items-center gap-3">
          {authed ? (
            <>
              <div className="flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1.5">
                <span className="h-2 w-2 rounded-full bg-emerald-500" />
                <span className="text-xs font-medium text-slate-700 max-w-[180px] truncate">
                  {user?.name || user?.email || "Signed in"}
                </span>
              </div>
              <button
                onClick={handleSignOut}
                className="rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 hover:border-slate-300 transition-colors"
              >
                Sign out
              </button>
            </>
          ) : (
            <div className="flex items-center gap-2">
              <Link
                href="/login"
                className="rounded-lg px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 transition-colors"
              >
                Sign in
              </Link>
              <Link
                href="/signup"
                className="rounded-lg bg-indigo-600 px-3.5 py-2 text-sm font-medium text-white hover:bg-indigo-700 shadow-sm transition-colors"
              >
                Create account
              </Link>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={() => setMobileOpen((v) => !v)}
          aria-label="Toggle navigation menu"
          aria-expanded={mobileOpen}
          className="md:hidden inline-flex items-center justify-center rounded-lg border border-slate-200 bg-white p-2 text-slate-600 hover:bg-slate-50 hover:text-slate-900"
        >
          {mobileOpen ? (
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
            </svg>
          ) : (
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
              <path strokeLinecap="round" strokeLinejoin="round" d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          )}
        </button>
      </div>

      {mobileOpen && (
        <div className="md:hidden border-t border-slate-200 bg-white px-4 py-3 space-y-1 animate-fade-in">
          {LINKS.map((link) => {
            const isActive =
              link.href === "/" ? pathname === "/" : pathname?.startsWith(link.href);
            const badge = link.badgeKey ? counts[link.badgeKey] : 0;
            return (
              <Link
                key={link.name}
                href={link.href} aria-current={isActive ? "page" : undefined}
                className={`flex items-center justify-between rounded-lg px-3 py-2.5 text-sm font-medium ${
                  isActive
                    ? "bg-indigo-50 text-indigo-700"
                    : "text-slate-700 hover:bg-slate-50"
                }`}
              >
                <span>{link.name}</span>
                {badge > 0 && (
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-semibold text-slate-600">
                    {badge}
                  </span>
                )}
              </Link>
            );
          })}
          <div className="pt-3 mt-2 border-t border-slate-100 flex items-center justify-between gap-2">
            {authed ? (
              <>
                <span className="text-xs font-medium text-slate-600 truncate">
                  {user?.name || user?.email || "Signed in"}
                </span>
                <button
                  onClick={handleSignOut}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
                >
                  Sign out
                </button>
              </>
            ) : (
              <div className="grid grid-cols-2 gap-2 w-full">
                <Link
                  href="/login"
                  className="text-center rounded-lg border border-slate-200 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
                >
                  Sign in
                </Link>
                <Link
                  href="/signup"
                  className="text-center rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-700"
                >
                  Create account
                </Link>
              </div>
            )}
          </div>
        </div>
      )}
    </header>
  );
}
