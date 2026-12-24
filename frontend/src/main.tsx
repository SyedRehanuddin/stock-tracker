import { Component, StrictMode, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { AuthProvider } from './app/auth';
import { ThemeProvider } from './app/theme';
import { receiveShared } from './site/share-in';
import { Site } from './site/Site';
import '@fontsource-variable/archivo/standard.css';
import './site/site.css';
import './site/motion.css';

class Safe extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed ? <main className="plain-fail"><h1 className="headline">This page stopped.</h1><p>If you had just changed something, reload to see whether it was saved.</p><button className="button" onClick={() => window.location.reload()}>Reload</button></main> : this.props.children;
  }
}
receiveShared();
createRoot(document.getElementById('root')!).render(<StrictMode><Safe><ThemeProvider><AuthProvider><Site /></AuthProvider></ThemeProvider></Safe></StrictMode>);
