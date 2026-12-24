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
  const rest = time => new Promise(done => setTimeout(done, time)); // let the screen show what is going on
  const PART = 1 << 20;
  const read = uri => {
    const id = call("openRead", uri), parts = [];
    try { for (let part; (part = call("readPart", id)); ) parts.push(decode(part)); } finally { call("close", id); }
    return parts;
  };
  const write = async (uri, blob) => {
    const id = call("openWrite", uri);
    try {
      for (let at = 0; at < blob.size; at += PART) {
        call("writePart", id, encode(new Uint8Array(await blob.slice(at, at + PART).arrayBuffer())));
        await rest(0);
      }
    } finally { call("close", id); }
  };
  const file = (name, uri) => ({
    kind: "file", name,
    async getFile() { return new File(read(uri), name); },
    async createWritable() {
      let parts = [];
      return {
        async write(data) { parts.push(data); },
        async close() { await rest(30); await write(uri, new Blob(parts)); },
        async abort() { parts = []; },
      };
    },
  });
  const folder = (name, uri) => ({
    kind: "directory", name,
    async getDirectoryHandle(child, options = {}) { return folder(child, call("find", uri, child, true, !!options.create)); },
    async getFileHandle(child, options = {}) { return file(child, call("find", uri, child, false, !!options.create)); },
    async removeEntry(child) { call("remove", call("find", uri, child, false, false)); },
    async *keys() { yield* call("names", uri); },
  });
  let waiting = null;
  window.djPicked = out => {
    const w = waiting; waiting = null;
    if (!w) return;
    if (out.error) w.reject(new DOMException(out.error, out.error)); else w.resolve(folder(out.name, out.uri));
  };
  window.showDirectoryPicker = (options = {}) => new Promise((resolve, reject) => {
    if (waiting) waiting.reject(new DOMException("AbortError", "AbortError"));
    waiting = { resolve, reject };
    window.DjPhone.pick(options.id === "contents");
  });
})();
