import { build } from 'esbuild';

const vendor = '../../cadmatch/studio/static/vendor';
const shared = { bundle: true, minify: true, format: 'esm', legalComments: 'inline' };

await build({ ...shared, entryPoints: ['three_entry.js'], outfile: `${vendor}/three.bundle.js` });
await build({
  ...shared,
  entryPoints: ['spark_entry.js'],
  outfile: `${vendor}/spark.bundle.js`,
  plugins: [{
    // Spark must use the same three.js as the viewer, not a second copy.
    name: 'shared-three',
    setup({ onResolve }) {
      onResolve({ filter: /^three(\/.*)?$/ }, () => ({ path: './three.bundle.js', external: true }));
    },
  }],
});
