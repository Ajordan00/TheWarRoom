'use client'

import { Show, UserButton, SignInButton, SignUpButton } from '@clerk/nextjs'
import Link from 'next/link'

export function NavButtons() {
  return (
    <nav className="nav" style={{ alignItems: 'center' }}>
      <Show when="signed-in">
        <Link className="button" href="/dashboard">Dashboard</Link>
        <Link className="button" href="/portfolio">Portfolio</Link>
        <UserButton />
      </Show>
      <Show when="signed-out">
        <SignInButton mode="redirect">
          <button className="button">Sign In</button>
        </SignInButton>
        <SignUpButton mode="redirect">
          <button className="button primary">Get Started</button>
        </SignUpButton>
      </Show>
    </nav>
  )
}
