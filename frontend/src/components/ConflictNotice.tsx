type Props = { message: string; onReload: () => void; disabled?: boolean };

export function ConflictNotice({ message, onReload, disabled = false }: Props) {
  return (
    <div role="alert" className="notice notice-conflict">
      {message}{" "}
      <button type="button" disabled={disabled} onClick={onReload}>
        Reload
      </button>
    </div>
  );
}
