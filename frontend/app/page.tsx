import type { Metadata } from 'next';
import { SignInPage } from './SignInPage';

export const metadata: Metadata = { title: 'Sign in | PredictiveCare' };

export default function LoginPage() {
  return <SignInPage />;
}
