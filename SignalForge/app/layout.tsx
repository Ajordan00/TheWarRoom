import './globals.css'
import { ClerkProvider } from '@clerk/nextjs'
import Link from 'next/link'
import { NavButtons } from './NavButtons'

export const metadata = {
  title: 'War Room',
  description: 'AI-powered equity screener and portfolio intelligence platform',
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <ClerkProvider>
      <html lang="en">
        <body>
          <header className="topbar" style={{ marginBottom: 0, borderRadius: 0, borderLeft: 0, borderRight: 0, borderTop: 0 }}>
            <Link href="/" className="brand" style={{ textDecoration: 'none' }}>
              <span className="muted" style={{ fontSize: 11 }}>WAR ROOM</span>
              <strong style={{ fontSize: 16, letterSpacing: 1 }}>Signal Intelligence</strong>
            </Link>
            <NavButtons />
          </header>
          {children}
          <footer style={{ padding: '24px 28px', color: 'var(--muted)', fontSize: 12, borderTop: '1px solid var(--line)', marginTop: 40 }}>
            War Room outputs are for educational and informational purposes only. This is not investment advice. Model signals do not constitute a recommendation to buy or sell any security.
          </footer>
        </body>
      </html>
    </ClerkProvider>
  )
}
