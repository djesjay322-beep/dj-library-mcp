// Gives the page the same showDirectoryPicker that Chrome has, backed by Android's own folder access.
(() => {
  if (!window.DjPhone || window.top !== window) return;
  const call = (method, ...args) => {
    const out = JSON.parse(window.DjPhone[method](...args));
    if (out.error) throw new DOMException(out.message || out.error, out.error);
    return out.value;
  };
  const encode = bytes => { let s = ""; for (let i = 0; i < bytes.length; i += 32768) s += String.fromCharCode(...bytes.subarray(i, i + 32768)); return btoa(s); };
  const decode = text => Uint8Array.from(atob(text), c => c.charCodeAt(0));
  const rest = () => new Promise(done => setTimeout(done, 30)); // let the screen show what is going on
  const file = (name, uri) => ({
    kind: "file", name,
    async getFile() { return new File([decode(call("read", uri))], name); },
    async createWritable() {
      let parts = [];
      return {
        async write(data) { parts.push(data); },
        async close() { await rest(); call("write", uri, encode(new Uint8Array(await new Blob(parts).arrayBuffer()))); },
        async abort() { parts = []; },
      };
    },
  });
  const folder = (name, uri) => ({
    kind: "directory", name,
    async getDirectoryHandle(child, options = {}) { return folder(child, call("find", uri, child, true, !!options.create)); },
    async getFileHandle(child, options = {}) { return file(child, call("find", uri, child, false, !!options.create)); },
    async *keys() { yield* call("names", uri); },
  });
  let waiting = null;
  window.djPicked = out => {
    const w = waiting; waiting = null;
    if (!w) return;
    if (out.error) w.reject(new DOMException(out.error, out.error)); else w.resolve(folder(out.name, out.uri));
  };
  window.showDirectoryPicker = () => new Promise((resolve, reject) => {
    if (waiting) waiting.reject(new DOMException("AbortError", "AbortError"));
    waiting = { resolve, reject };
    window.DjPhone.pick();
  });
})();
