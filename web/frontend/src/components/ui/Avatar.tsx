import React, { useState } from 'react';
import { Bell, BookOpen } from 'lucide-react';
import { getAvatarBg, getInitialChar } from '../../utils/format';

interface AvatarProps {
  name?: string;
  url?: string;
  size?: number;
  folderType?: 'subscription' | 'service' | null;
  className?: string;
  onClick?: (e: React.MouseEvent) => void;
  title?: string;
}

export const Avatar: React.FC<AvatarProps> = ({
  name,
  url,
  size = 40,
  folderType = null,
  className = '',
  onClick,
  title,
}) => {
  const [imgBroken, setImgBroken] = useState(false);

  if (folderType === 'subscription') {
    return (
      <div
        className={`wx-avatar ${className}`}
        style={{
          width: size,
          height: size,
          background: 'var(--folder-sub)',
          cursor: onClick ? 'pointer' : undefined,
        }}
        onClick={onClick}
        title={title || '订阅号消息'}
      >
        <BookOpen size={Math.round(size * 0.5)} strokeWidth={1.85} />
      </div>
    );
  }

  if (folderType === 'service') {
    return (
      <div
        className={`wx-avatar ${className}`}
        style={{
          width: size,
          height: size,
          background: 'var(--folder-srv)',
          cursor: onClick ? 'pointer' : undefined,
        }}
        onClick={onClick}
        title={title || '服务号'}
      >
        <Bell size={Math.round(size * 0.5)} strokeWidth={1.85} />
      </div>
    );
  }

  const bg = getAvatarBg(name);
  const initial = getInitialChar(name);
  const showImage = Boolean(url) && !imgBroken;

  return (
    <div
      className={`wx-avatar ${className}`}
      style={{
        width: size,
        height: size,
        fontSize: Math.max(11, Math.round(size * 0.38)),
        background: bg,
        cursor: onClick ? 'pointer' : undefined,
      }}
      onClick={onClick}
      title={title || name}
    >
      {showImage ? (
        <img
          src={url}
          alt={name || '头像'}
          loading="lazy"
          onError={() => setImgBroken(true)}
        />
      ) : (
        <span>{initial}</span>
      )}
    </div>
  );
};
