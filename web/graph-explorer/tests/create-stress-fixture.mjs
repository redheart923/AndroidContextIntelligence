// Explicit test-only fixture, never bundled into the runtime or auto-loaded.
import {mkdir,writeFile} from 'node:fs/promises';
const nodes=Array.from({length:121},(_,i)=>({node_id:`test:${i}`,node_type:'TEST_CLASS',display_name:i?`测试节点 ${i}`:'测试根节点',qualified_name:`test.fixture.Node${i}`}));
const edges=Array.from({length:2400},(_,i)=>({edge_id:`test-edge:${i}`,edge_type:'TEST_RELATION',from_node_id:'test:0',to_node_id:`test:${Math.floor(i/20)+1}`,extractor:'test-fixture'}));
await mkdir('artifacts',{recursive:true});
await writeFile('artifacts/test-only.stress.local.json',JSON.stringify({schema_version:1,root_node_id:'test:0',metadata:{test_fixture:true},nodes,edges}));
