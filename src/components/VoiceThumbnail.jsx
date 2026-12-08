import { UserSound } from "@phosphor-icons/react";
import { voiceThumbnailUrl } from "../voice-library.js";

export function VoiceThumbnail({ voice, className = "", size = 46 }) {
  const url = voiceThumbnailUrl(voice);
  return (
    <span className={`voice-thumbnail ${className}`} style={{ width: size, height: size }} aria-hidden="true">
      {url
        ? <img src={url} alt="" loading="lazy" draggable="false" />
        : <UserSound size={Math.round(size * 0.44)} />}
    </span>
  );
}
