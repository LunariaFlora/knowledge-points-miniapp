// Standard font sizes come from the pre-enlargement source at 4416a9c.
const KEY = 'readingMode';
const FONT_PAIRS = [["21-42", 21.0, 42.0], ["22-44", 22.0, 44.0], ["23-42", 23.0, 42.0], ["23-44", 23.0, 44.0], ["24-42", 24.0, 42.0], ["24-44", 24.0, 44.0], ["25-42", 25.0, 42.0], ["25-44", 25.0, 44.0], ["26-42", 26.0, 42.0], ["26-44", 26.0, 44.0], ["27-42", 27.0, 42.0], ["27-44", 27.0, 44.0], ["28-42", 28.0, 42.0], ["28-44", 28, 44.0], ["29-40", 29.0, 40.0], ["29-42", 29.0, 42.0], ["29-44", 29.0, 44.0], ["30-40", 30.0, 40.0], ["30-42", 30.0, 42.0], ["30-44", 30.0, 44.0], ["31-40", 31.0, 40.0], ["31-42", 31.0, 42.0], ["32-40", 32.0, 40.0], ["32-44", 32.0, 44.0], ["33-40", 33.0, 40.0], ["33-44", 33.0, 44.0], ["34-44", 34.0, 44.0], ["35-44", 35.0, 44.0], ["36-40", 36.0, 40.0], ["36-44", 36.0, 44.0], ["37-41", 37.0, 41.0], ["37-44", 37.0, 44.0], ["38-44", 38.0, 44.0], ["38-47", 38.0, 47.0], ["38-48", 38, 48.0], ["40-44", 40.0, 44.0], ["42-46", 42.0, 46.0], ["43-47", 43.0, 47.0], ["44-48", 44.0, 48.0], ["46-51", 46.0, 51.0], ["48-53", 48.0, 53.0], ["48-54", 48.0, 54.0], ["52-57", 52.0, 57.0], ["59-65", 59.0, 65.0]];
function current() {
  return wx.getStorageSync(KEY) === 'standard' ? 'standard' : 'care';
}
function style(mode) {
  return FONT_PAIRS.map(([key, standard, care]) => `--reading-${key}:${mode === 'standard' ? standard : care}rpx`).join(';');
}
function apply(page) {
  const readingMode = current();
  const data = { readingMode, readingStyle: style(readingMode) };
  page.setData(data);
  const tab = typeof page.getTabBar === 'function' && page.getTabBar();
  if (tab) tab.setData(data);
}
function set(mode) {
  if (!['standard', 'care'].includes(mode)) return false;
  // Persist first: a failed storage write must not appear to have succeeded.
  wx.setStorageSync(KEY, mode);
  getCurrentPages().forEach(apply);
  return true;
}
function register(options) {
  const mode = current();
  options.data = Object.assign({}, options.data, {readingMode: mode, readingStyle: style(mode)});
  for (const hook of ['onLoad', 'onShow']) {
    const original = options[hook];
    options[hook] = function(...args) {
      apply(this);
      return original && original.apply(this, args);
    };
  }
  return Page(options);
}
module.exports = {current, style, apply, set, register};
