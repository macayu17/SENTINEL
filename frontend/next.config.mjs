/** @type {import('next').NextConfig} */
const nextConfig = {
  devIndicators: false,
  rewrites: async () => [{ source: '/aurora', destination: 'https://sentinel-aurora.vercel.app/' }],
};

export default nextConfig;
