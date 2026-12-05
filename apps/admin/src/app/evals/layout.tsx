import type { Metadata } from 'next';
import './evals.css';

export const metadata: Metadata = {
  title: 'Evals · Selva Admin',
};

export default function EvalsLayout({ children }: { children: React.ReactNode }) {
  return <div className="evals flex min-h-screen flex-col bg-slate-900">{children}</div>;
}
