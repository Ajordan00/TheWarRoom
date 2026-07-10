import { SignUp } from '@clerk/nextjs'

export default function SignUpPage() {
  return (
    <main className="shell" style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '80vh' }}>
      <SignUp />
    </main>
  )
}
