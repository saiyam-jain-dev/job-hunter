import Nav from "../components/Nav";
import "./globals.css";

export const metadata = {
  title: "JobHunter — Smart Job Board & Application Workspace",
  description: "Find fresh jobs, tailor your resume with AI, and track applications.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en" className="h-full">
      <body className="min-h-full bg-slate-50 text-slate-900 antialiased selection:bg-indigo-600 selection:text-white flex flex-col">
        <Nav />
        <main className="flex-1 w-full max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-6 sm:py-8">
          {children}
        </main>
      </body>
    </html>
  );
}
