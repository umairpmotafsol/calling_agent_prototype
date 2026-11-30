// web/ is its own app inside the Python repo, so pin the root here.
const root = import.meta.dirname;

/** @type {import('next').NextConfig} */
export default { outputFileTracingRoot: root, turbopack: { root } };
