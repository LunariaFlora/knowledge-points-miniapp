function formatWatchDuration(seconds) {
  const rawSeconds = Math.max(0, Number(seconds) || 0);
  if (!rawSeconds) return "-";
  const totalMinutes = Math.max(1, Math.round(rawSeconds / 60));
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (!hours) return `${minutes}分`;
  return minutes ? `${hours}时${minutes}分` : `${hours}时`;
}

module.exports = { formatWatchDuration };
