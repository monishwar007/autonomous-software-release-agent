import React from 'react';

export class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null, info: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, info) {
    this.setState({ error, info });
  }

  render() {
    if (this.state.hasError) {
      return (
        <div style={{ color: '#fda4af', background: '#090d16', padding: 24, fontFamily: 'monospace' }}>
          <h3>Dashboard Error</h3>
          <pre>{this.state.error?.toString?.() || 'Unknown error'}</pre>
          <pre>{this.state.info?.componentStack || ''}</pre>
        </div>
      );
    }
    return this.props.children;
  }
}
