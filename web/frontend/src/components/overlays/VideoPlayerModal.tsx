import React, { useEffect, useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { Download, Volume2, VolumeX, X } from 'lucide-react';
import { useWorkbench } from '../../context/WorkbenchContext';

export const VideoPlayerModal: React.FC = () => {
  const { videoModal, closeVideoModal } = useWorkbench();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [muted, setMuted] = useState(false);
  const [rate, setRate] = useState(1);

  useEffect(() => {
    if (!videoModal.open) return;
    const onKey = (e: KeyboardEvent) => {
      const v = videoRef.current;
      if (!v) return;
      if (e.key === ' ') {
        e.preventDefault();
        if (v.paused) v.play().catch(() => {});
        else v.pause();
      } else if (e.key.toLowerCase() === 'm') {
        v.muted = !v.muted;
        setMuted(v.muted);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [videoModal.open]);

  if (!videoModal.open) return null;

  return (
    <Dialog.Root open={videoModal.open} onOpenChange={(o) => !o && closeVideoModal()}>
      <Dialog.Portal>
        <Dialog.Content className="media-window-overlay" aria-label="视频独立查看窗">
          <Dialog.Title style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0,0,0,0)' }}>
            {videoModal.title || '视频播放器'}
          </Dialog.Title>
          <div className="media-window-topbar">
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
              <span style={{ fontWeight: 600, fontSize: 13.5 }}>{videoModal.title || '视频播放'}</span>
              {videoModal.sub ? (
                <span style={{ fontSize: 12, color: '#9ca3af' }}>{videoModal.sub}</span>
              ) : null}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <select
                value={rate}
                onChange={(e) => {
                  const next = Number(e.target.value);
                  setRate(next);
                  if (videoRef.current) videoRef.current.playbackRate = next;
                }}
                style={{
                  height: 28,
                  padding: '0 8px',
                  borderRadius: 6,
                  background: 'rgba(255,255,255,0.1)',
                  border: '1px solid rgba(255,255,255,0.16)',
                  color: '#fff',
                  fontSize: 12,
                }}
                aria-label="播放倍速"
              >
                <option value={1}>1.0x</option>
                <option value={1.25}>1.25x</option>
                <option value={1.5}>1.5x</option>
                <option value={2}>2.0x</option>
              </select>

              <button
                type="button"
                className="icon-btn"
                style={{ color: '#e5e7eb' }}
                onClick={() => {
                  if (videoRef.current) {
                    videoRef.current.muted = !videoRef.current.muted;
                    setMuted(videoRef.current.muted);
                  }
                }}
                title="静音切换 (M)"
              >
                {muted ? <VolumeX size={16} /> : <Volume2 size={16} />}
              </button>

              <a
                href={videoModal.url}
                download
                className="icon-btn"
                style={{ color: '#e5e7eb', textDecoration: 'none' }}
                title="保存视频原片"
              >
                <Download size={16} />
              </a>

              <button
                type="button"
                className="icon-btn"
                style={{ color: '#fff' }}
                onClick={closeVideoModal}
                title="关闭 (ESC)"
              >
                <X size={18} />
              </button>
            </div>
          </div>

          <div
            className="media-window-stage"
            onClick={(e) => {
              if (e.target === e.currentTarget) closeVideoModal();
            }}
          >
            <video
              ref={videoRef}
              src={videoModal.url}
              controls
              autoPlay
              playsInline
              style={{
                maxWidth: '88vw',
                maxHeight: 'calc(100vh - 90px)',
                borderRadius: 12,
                background: '#000',
                boxShadow: '0 24px 64px rgba(0,0,0,0.6)',
              }}
            />
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
};
