import React from 'react';
import ReactDOM from 'react-dom/client';
import './styles/tokens.css';
import './styles/app.css';
import './styles/health.css';
import App from './App';

async function bootstrap() {
  // 仅开发模式：地址带 ?mock=<场景> 时装上本地假后端；生产构建会整段剔除
  if (import.meta.env.DEV) {
    const scenario = new URLSearchParams(window.location.search).get('mock');
    if (scenario) {
      const { installHealthMock } = await import('./dev/mockHealth');
      installHealthMock(scenario);
    }
  }
  ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>,
  );
}

void bootstrap();
