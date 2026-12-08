import React, { useState, useRef, useCallback } from 'react';
import { BookOpen } from 'lucide-react';

const DraggableLearnButton = ({ onOpenLearn }) => {
  const [position, setPosition] = useState({ x: window.innerWidth - 150, y: window.innerHeight - 76 });
  const [isDragging, setIsDragging] = useState(false);

  const dragState = useRef({
    longPressTimer: null,
    isDragging: false,
    startX: 0,
    startY: 0,
    initialX: 0,
    initialY: 0,
    hasMoved: false,
  });

  const handlePointerMove = useCallback((e) => {
    if (!dragState.current.isDragging) {
      const dx = Math.abs(e.clientX - dragState.current.startX);
      const dy = Math.abs(e.clientY - dragState.current.startY);
      if (dx > 5 || dy > 5) {
        clearTimeout(dragState.current.longPressTimer);
        dragState.current.hasMoved = true;
      }
      return;
    }

    const dx = e.clientX - dragState.current.startX;
    const dy = e.clientY - dragState.current.startY;
    const newX = Math.max(0, Math.min(window.innerWidth - 130, dragState.current.initialX + dx));
    const newY = Math.max(0, Math.min(window.innerHeight - 50, dragState.current.initialY + dy));
    setPosition({ x: newX, y: newY });
  }, []);

  const handlePointerUp = useCallback(() => {
    clearTimeout(dragState.current.longPressTimer);
    window.removeEventListener('pointermove', handlePointerMove);
    window.removeEventListener('pointerup', handlePointerUp);

    if (dragState.current.isDragging) {
      setIsDragging(false);
      dragState.current.isDragging = false;
    } else if (!dragState.current.hasMoved) {
      if (typeof onOpenLearn === 'function') {
        onOpenLearn();
      } else {
        window.open('/learning-hub', '_blank', 'noopener,noreferrer');
      }
    }
  }, [handlePointerMove, onOpenLearn]);

  const handlePointerDown = (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    dragState.current.startX = e.clientX;
    dragState.current.startY = e.clientY;
    dragState.current.initialX = position.x;
    dragState.current.initialY = position.y;
    dragState.current.hasMoved = false;

    dragState.current.longPressTimer = setTimeout(() => {
      setIsDragging(true);
      dragState.current.isDragging = true;
    }, 250);

    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
  };

  return (
    <button
      onPointerDown={handlePointerDown}
      title="Learn (OTP protected) — Long press to drag"
      style={{
        position: 'fixed',
        left: `${position.x}px`,
        top: `${position.y}px`,
        background: 'var(--primary)',
        border: isDragging ? '2px dashed #ffffff' : '1px solid var(--primary-bright)',
        color: '#ffffff',
        padding: '10px 18px',
        borderRadius: 8,
        cursor: isDragging ? 'grabbing' : 'pointer',
        fontWeight: 700,
        fontSize: '0.85rem',
        zIndex: 9999,
        userSelect: 'none',
        touchAction: 'none',
        display: 'flex',
        alignItems: 'center',
        gap: 8,
        boxShadow: '0 6px 20px rgba(37, 99, 235, 0.3)',
      }}
    >
      <BookOpen size={16} />
      Learn
    </button>
  );
};

export default DraggableLearnButton;
