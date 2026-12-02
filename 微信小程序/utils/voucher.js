function decodeValue(value) {
  let result = String(value || "");
  for (let index = 0; index < 3; index += 1) {
    try {
      const decoded = decodeURIComponent(result);
      if (decoded === result) break;
      result = decoded;
    } catch (_) { break; }
  }
  return result;
}

function parseScanPayload(raw) {
  const source = decodeValue(raw);
  const sceneMatch = source.match(/[?&]scene=([^&#]+)/i);
  const scene = decodeValue(sceneMatch ? sceneMatch[1] : source);
  const compact = scene.match(/(?:^|[?&])p(\d+)v([A-Za-z0-9]+)$/i);
  if (compact) return { pickupId: Number(compact[1]), voucherCode: compact[2].toUpperCase() };
  const legacy = scene.match(/(?:^|[?&])p=(\d+)&v=([A-Za-z0-9]+)/i);
  if (legacy) return { pickupId: Number(legacy[1]), voucherCode: legacy[2].toUpperCase() };
  const query = source.match(/[?&](?:pickupId|id)=(\d+).*?[?&](?:voucherCode|code)=([A-Za-z0-9]+)/i);
  if (query) return { pickupId: Number(query[1]), voucherCode: query[2].toUpperCase() };
  return null;
}

module.exports = { parseScanPayload };
