// From qa/code-editor: npm ci && node build.js. Commit the JS and notices together.
import {build} from 'esbuild';
import {readFileSync, writeFileSync, existsSync} from 'node:fs';
import {dirname} from 'node:path';
const out = '../../static/vendor/codemirror';
const result = await build({
    entryPoints: ['vendor.js'], bundle: true, format: 'esm', minify: true, target: 'es2020',
    outfile: out + '.js', metafile: true, write: false, banner: {js:'/*! CodeMirror 6 and dependencies. See codemirror.LICENSE.txt */'},
});
const notices = new Map();
for (const file of Object.keys(result.metafile.inputs)) {
    if (!file.startsWith('node_modules/')) continue;
    let dir = dirname(file);
    while (!existsSync(dir + '/LICENSE') && dir !== '.') dir = dirname(dir);
    if (dir === '.') throw Error('Missing license for ' + file);
    const pkg = JSON.parse(readFileSync(dir + '/package.json'));
    const name = pkg.name + '@' + pkg.version;
    notices.set(name, name + '\n\n' + readFileSync(dir + '/LICENSE', 'utf8').trim());
}
writeFileSync(out + '.LICENSE.txt', [...notices.values()].sort().join('\n\n----\n\n') + '\n');
writeFileSync(out + '.js', result.outputFiles[0].contents);
