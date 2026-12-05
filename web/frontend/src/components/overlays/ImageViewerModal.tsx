import React, { useCallback, useEffect, useRef, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import {
  ChevronLeft,
  ChevronRight,
  Download,
  ExternalLink,
  Maximize2,
  RotateCcw,
  RotateCw,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { useWorkbench } from '../../context/WorkbenchContext';

export const ImageViewerModal: React.FC = () => {
  const { lightbox, closeLightbox } = useWorkbench();
  const [index, setIndex] = useState(0);
  const [scale, setScale] = useState(1);
  const [rotate, setRotate] = useState(0);
  const [pos, setPos] = useState({ x: 0, y: 0 });
  const [naturalDim, setNaturalDim] = useState<{ w: number; h: number } | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  const draggingRef = useRef<{ active: boolean; sx: number; sy: number; ox: number; oy: number }>({
    active: false,
    sx: 0,
    sy: 0,
    ox: 0,
    oy: 0,
  });

  const resetTransform = useCallback(() => {
    setScale(1);
    setRotate(0);
    setPos({ x: 0, y: 0 });
  }, []);

  useEffect(() => {
    if (lightbox.open) {
      setIndex(lightbox.index);
      resetTransform();
      setNaturalDim(null);
      setLoading(true);
      setFailed(false);
    }
  }, [lightbox.open, lightbox.index, resetTransform]);

  const total = lightbox.images.length;
  const current = lightbox.images[index] || null;

  const goPrev = useCallback(() => {
    if (total <= 1) return;
    setIndex((i) => (i - 1 + total) % total);
    resetTransform();
    setNaturalDim(null);
    setLoading(true);
    setFailed(false);
  }, [resetTransform, total]);

  const goNext = useCallback(() => {
    if (total <= 1) return;
    setIndex((i) => (i + 1) % total);
    resetTransform();
    setNaturalDim(null);
    setLoading(true);
    setFailed(false);
  }, [resetTransform, total]);

  useEffect(() => {
    if (!lightbox.open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'ArrowLeft') goPrev();
      else if (e.key === 'ArrowRight') goNext();
      else if (e.key === '+' || e.key === '=') setScale((s) => Math.min(5, +(s + 0.25).toFixed(2)));
      else if (e.key === '-') setScale((s) => Math.max(0.25, +(s - 0.25).toFixed(2)));
      else if (e.key === '0') resetTransform();
      else if (e.key.toLowerCase() === 'r') {
        setRotate((r) => (e.shiftKey ? (r - 90 + 360) % 360 : (r + 90) % 360));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [goNext, goPrev, lightbox.open, resetTransform]);

  if (!lightbox.open || !current) return null;

  const qualityLabel = naturalDim
    ? naturalDim.w >= 1000 || naturalDim.h >= 1000
      ? '高清原图'
      : naturalDim.w <= 320 && naturalDim.h <= 320
        ? '本机缩略图'
        : '标准画质'
    : '解码中';

  return (
    <Dialog.Root open={lightbox.open} onOpenChange={(o) => !o && closeLightbox()}>
      <Dialog.Portal>
        <Dialog.Content className="media-window-overlay" aria-label="高清图片独立查看窗">
          <Dialog.Title style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0,0,0,0)' }}>
            图片独立查看器
          </Dialog.Title>
          <div className="media-window-topbar">
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
              <span
                style={{
                  padding: '2px 8px',
                  borderRadius: 99,
                  background: 'rgba(7, 193, 96, 0.22)',
                  color: '#4ade80',
                  fontSize: 11,
                  fontWeight: 600,
                }}
              >
                {qualityLabel}
              </span>
              {naturalDim ? (
                <span className="tabular-nums" style={{ fontSize: 12, color: '#9ca3af' }}>
                  {naturalDim.w} × {naturalDim.h}
                </span>
              ) : null}
              {total > 1 ? (
                <span className="tabular-nums" style={{ fontSize: 12, color: '#d1d5db' }}>
                  {index + 1} / {total}
                </span>
              ) : null}
              {current.caption || current.sender ? (
                <span
                  style={{
                    fontSize: 12,
                    color: '#9ca3af',
                    whiteSpace: 'nowrap',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    maxWidth: 280,
                  }}
                >
                  {[current.sender, current.time, current.caption].filter(Boolean).join(' · ')}
                </span>
              ) : null}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <button
                type="button"
                className="icon-btn"
                style={{ color: '#e5e7eb' }}
                onClick={() => setScale((s) => Math.max(0.25, +(s - 0.25).toFixed(2)))}
                title="缩小 (-)"
              >
                <ZoomOut size={16} />
              </button>
              <span className="tabular-nums" style={{ minWidth: 46, textAlign: 'center', fontSize: 12 }}>
                {Math.round(scale * 100)}%
              </span>
              <button
                type="button"
                className="icon-btn"
                style={{ color: '#e5e7eb' }}
                onClick={() => setScale((s) => Math.min(5, +(s + 0.25).toFixed(2)))}
                title="放大 (+)"
              >
                <ZoomIn size={16} />
              </button>
              <button
                type="button"
                className="icon-btn"
                style={{ color: '#e5e7eb' }}
                onClick={resetTransform}
                title="1:1 复位 (0)"
              >
                <Maximize2 size={15} />
              </button>
              <button
                type="button"
                className="icon-btn"
                style={{ color: '#e5e7eb' }}
                onClick={() => setRotate((r) => (r - 90 + 360) % 360)}
                title="逆时针旋转 (Shift+R)"
              >
                <RotateCcw size={15} />
              </button>
              <button
                type="button"
                className="icon-btn"
                style={{ color: '#e5e7eb' }}
                onClick={() => setRotate((r) => (r + 90) % 360)}
                title="顺时针旋转 (R)"
              >
                <RotateCw size={15} />
              </button>
              <a
                href={current.url}
                download="wechat_image.jpg"
                className="icon-btn"
                style={{ color: '#e5e7eb', textDecoration: 'none' }}
                title="下载本机原图"
              >
                <Download size={15} />
              </a>
              <a
                href={current.url}
                target="_blank"
                rel="noreferrer"
                className="icon-btn"
                style={{ color: '#e5e7eb', textDecoration: 'none' }}
                title="新标签打开"
              >
                <ExternalLink size={15} />
              </a>
              <button
                type="button"
                className="icon-btn"
                style={{ color: '#fff', marginLeft: 4 }}
                onClick={closeLightbox}
                title="关闭 (ESC)"
              >
                <X size={18} />
              </button>
            </div>
          </div>

          <div
            className="media-window-stage"
            onWheel={(e) => {
              e.preventDefault();
              const delta = e.deltaY < 0 ? 0.15 : -0.15;
              setScale((s) => Math.max(0.25, Math.min(5, +(s + delta).toFixed(2))));
            }}
            onMouseDown={(e) => {
              if (e.target !== e.currentTarget && (e.target as HTMLElement).tagName === 'IMG') {
                draggingRef.current = {
                  active: true,
                  sx: e.clientX,
                  sy: e.clientY,
                  ox: pos.x,
                  oy: pos.y,
                };
              } else if (e.target === e.currentTarget) {
                closeLightbox();
              }
            }}
            onMouseMove={(e) => {
              if (!draggingRef.current.active) return;
              setPos({
                x: draggingRef.current.ox + (e.clientX - draggingRef.current.sx),
                y: draggingRef.current.oy + (e.clientY - draggingRef.current.sy),
              });
            }}
            onMouseUp={() => {
              draggingRef.current.active = false;
            }}
            onMouseLeave={() => {
              draggingRef.current.active = false;
            }}
          >
            {total > 1 ? (
              <button
                type="button"
                className="media-nav-arrow"
                style={{ left: 20 }}
                onClick={goPrev}
                aria-label="上一张"
              >
                <ChevronLeft size={20} />
              </button>
            ) : null}

            {loading && !failed ? (
              <div style={{ color: '#9ca3af', fontSize: 13, position: 'absolute' }}>
                正在解码本机图片...
              </div>
            ) : null}

            {failed ? (
              <div style={{ color: '#9ca3af', fontSize: 13 }}>
                该图片未在微信本地目录留存缓存原件
              </div>
            ) : (
              <img
                src={current.url}
                alt={current.caption || '聊天图片'}
                draggable={false}
                onLoad={(e) => {
                  const el = e.currentTarget;
                  setNaturalDim({ w: el.naturalWidth || 0, h: el.naturalHeight || 0 });
                  setLoading(false);
                }}
                onError={() => {
                  setLoading(false);
                  setFailed(true);
                }}
                style={{
                  maxWidth: '88vw',
                  maxHeight: total > 1 ? 'calc(100vh - 140px)' : 'calc(100vh - 76px)',
                  objectFit: 'contain',
                  cursor: scale > 1 ? 'grab' : 'default',
                  transform: `translate(${pos.x}px, ${pos.y}px) scale(${scale}) rotate(${rotate}deg)`,
                  transition: draggingRef.current.active ? 'none' : 'transform 120ms ease-out',
                  display: loading ? 'none' : 'block',
                }}
              />
            )}

            {total > 1 ? (
              <button
                type="button"
                className="media-nav-arrow"
                style={{ right: 20 }}
                onClick={goNext}
                aria-label="下一张"
              >
                <ChevronRight size={20} />
              </button>
            ) : null}
          </div>

          {total > 1 ? (
            <div className="media-filmstrip">
              {lightbox.images.slice(0, 60).map((it, idx) => (
                <button
                  key={`${it.url}-${idx}`}
                  type="button"
                  className={`filmstrip-thumb ${idx === index ? 'active' : ''}`}
                  onClick={() => {
                    setIndex(idx);
                    resetTransform();
                    setLoading(true);
                    setFailed(false);
                  }}
                >
                  <img src={it.url} alt="" loading="lazy" />
                </button>
              ))}
            </div>
          ) : null}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
};
