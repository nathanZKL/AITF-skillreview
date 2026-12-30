type Props = { message: string; onReload: () => void };

export function ConflictNotice({ message, onReload }: Props) {
  return (
    <div role="alert" className="notice notice-conflict">
      {message}{" "}
      <button type="button" onClick={onReload}>
        Reload
      </button>
    </div>
  );
}
