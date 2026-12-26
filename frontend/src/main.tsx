import { Component, StrictMode, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { AuthProvider } from './app/auth';
import { ThemeProvider } from './app/theme';
import { receiveShared } from './site/share-in';
import { Mark } from './site/Frame';
import { Ground } from './site/parts';
import { Site } from './site/Site';
import '@fontsource-variable/big-shoulders/opsz.css';
import '@fontsource-variable/public-sans';
import './site/site.css';
import './site/motion.css';

/** Looks like the other pages, but is only plain markup: whatever broke the page must not break this one too. */
class Safe extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed ? <div className="field door door-alone" data-tone="none"><header className="top"><Mark href="/" /></header>
      <main className="door-main"><div className="door-words"><h1 className="headline">This page stopped.</h1><p>Something on it broke. If you had just changed something, reload to see whether it was saved.</p>
        <div className="actions"><button className="button" onClick={() => window.location.reload()}>Reload</button><a className="button button-line" href="/">Go to the home page</a></div></div></main><Ground line="cut" /></div> : this.props.children;
  }
}
receiveShared();
createRoot(document.getElementById('root')!).render(<StrictMode><Safe><ThemeProvider><AuthProvider><Site /></AuthProvider></ThemeProvider></Safe></StrictMode>);
