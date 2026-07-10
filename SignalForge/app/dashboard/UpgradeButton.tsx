'use client'

import { useState } from 'react'

export function UpgradeButton() {
  const [loading, setLoading] = useState(false)

  async function handleClick() {
    setLoading(true)
    try {
      const res = await fetch('/api/checkout', { method: 'POST' })
      const data = await res.json()
      if (data.url) {
        window.location.href = data.url
      } else {
        alert(data.error ?? 'Checkout failed — please try again.')
        setLoading(false)
      }
    } catch {
      alert('Network error — please try again.')
      setLoading(false)
    }
  }

  return (
    <button className="button primary" onClick={handleClick} disabled={loading}>
      {loading ? 'Redirecting…' : 'Upgrade to Pro — $30/mo'}
    </button>
  )
}
