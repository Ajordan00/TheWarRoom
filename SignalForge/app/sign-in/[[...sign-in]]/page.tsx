import { SignIn } from '@clerk/nextjs'

export default function SignInPage() {
  return (
    <main className="shell" style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '80vh' }}>
      <SignIn />
    </main>
  )
}
