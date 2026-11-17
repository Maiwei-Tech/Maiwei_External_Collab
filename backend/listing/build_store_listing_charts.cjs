// From repository root: node backend/listing/build_store_listing_charts.cjs
const path = require('node:path');
const modules = process.env.LISTING_FRONTEND_NODE_MODULES || path.resolve(__dirname, '../../pure-admin-thin/node_modules');
require(path.join(modules, 'esbuild')).build({
  entryPoints: [path.join(__dirname, 'public/store-listing-charts.entry.js')],
  outfile: path.join(__dirname, 'public/store-listing-charts.bundle.js'),
  nodePaths: [modules], bundle: true, minify: true, target: ['es2020'],
  legalComments: 'inline', banner: { js: '/* Generated: ECharts 6.0.0, Apache-2.0. Run node backend/listing/build_store_listing_charts.cjs */' }
}).catch(error => { console.error(error); process.exit(1); });
