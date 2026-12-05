import React from 'react';
import { PanelResizeHandle } from 'react-resizable-panels';

interface ResizeHandleProps {
  id?: string;
  label?: string;
  onReset?: () => void;
}

export const ResizeHandle: React.FC<ResizeHandleProps> = ({
  id,
  label = '拖动调整分栏宽度，双击恢复默认宽度',
  onReset,
}) => {
  return (
    <PanelResizeHandle
      id={id}
      className="panel-resize-handle"
      aria-label={label}
      title={label}
      onDoubleClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        try {
          onReset?.();
        } catch {
          // Guard against unmeasured panel layout in headless test environments
        }
      }}
    >
      <span className="panel-resize-grip" />
    </PanelResizeHandle>
  );
};
