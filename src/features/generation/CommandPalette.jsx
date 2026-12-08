import { useState } from "react";
import { Modal } from "../../components/StudioUI.jsx";

export function CommandPalette({ commands, onClose }) {
  const [query, setQuery] = useState("");
  const [activeId, setActiveId] = useState(null);
  const term = query.trim().toLocaleLowerCase();
  const matches = commands.filter(({ label, keys }) => `${label} ${keys || ""}`.toLocaleLowerCase().includes(term));
  const enabled = matches.filter(({ disabled }) => !disabled);
  const active = enabled.find(({ id }) => id === activeId) || enabled[0];

  const run = (command) => {
    if (!command || command.disabled) return;
    onClose();
    command.run();
  };

  return (
    <Modal title="コマンドパレット" onClose={onClose}>
      <div className="production-command-palette">
        <input autoFocus aria-label="コマンドを検索" placeholder="コマンドを検索" value={query}
          onChange={(event) => { setQuery(event.target.value); setActiveId(null); }}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing || event.keyCode === 229) return;
            if (event.key === "Enter") {
              event.preventDefault();
              run(active);
            } else if (enabled.length && ["ArrowDown", "ArrowUp"].includes(event.key)) {
              event.preventDefault();
              const direction = event.key === "ArrowDown" ? 1 : -1;
              const next = enabled[(enabled.indexOf(active) + direction + enabled.length) % enabled.length];
              setActiveId(next.id);
              document.getElementById(`production-command-${next.id}`)?.scrollIntoView({ block: "nearest" });
            }
          }} />
        <div className="production-command-list" aria-label="コマンド一覧">
          {matches.map((command) => (
            <button key={command.id} id={`production-command-${command.id}`} type="button" disabled={command.disabled}
              className={active?.id === command.id ? "active" : ""} onClick={() => run(command)}>
              {command.label}{command.keys && <kbd>{command.keys}</kbd>}
            </button>
          ))}
          {!matches.length && <p>該当するコマンドはありません</p>}
        </div>
      </div>
    </Modal>
  );
}
