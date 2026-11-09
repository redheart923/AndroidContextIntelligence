// Pure graph operations. Imported files never leave the browser.
export function readGraph(value) {
  if (!value || value.schema_version !== 1 || !Array.isArray(value.nodes) || !Array.isArray(value.edges)) throw new Error('需要 schema_version=1 且包含 nodes、edges 的图谱 JSON。');
  if (value.nodes.length > 20000 || value.edges.length > 50000) throw new Error('原型最多载入 20,000 节点、50,000 关系，请导出更小的子图。');
  const nodes = new Map();
  for (const item of value.nodes) {
    if (!item || typeof item.node_id !== 'string' || !item.node_id || typeof item.node_type !== 'string' || typeof item.display_name !== 'string' || nodes.has(item.node_id)) throw new Error('节点字段缺失或 node_id 重复。');
    nodes.set(item.node_id, {...item, qualified_name: typeof item.qualified_name === 'string' ? item.qualified_name : item.display_name});
  }
  const edgeIds = new Set();
  const edges = value.edges.map(item => {
    if (!item || typeof item.edge_id !== 'string' || !item.edge_id || edgeIds.has(item.edge_id) || typeof item.edge_type !== 'string' || !nodes.has(item.from_node_id) || !nodes.has(item.to_node_id)) throw new Error('关系字段缺失、ID 重复或引用了不存在的节点。');
    edgeIds.add(item.edge_id);
    return {...item};
  });
  const adjacency = new Map([...nodes.keys()].map(id => [id, []]));
  for (const edge of edges) {
    adjacency.get(edge.from_node_id).push(edge);
    if (edge.to_node_id !== edge.from_node_id) adjacency.get(edge.to_node_id).push(edge);
  }
  return {nodes, edges, adjacency, metadata: value.metadata && typeof value.metadata === 'object' ? value.metadata : {}, root: nodes.has(value.root_node_id) ? value.root_node_id : nodes.keys().next().value};
}

export function searchNodes(graph, query, limit = 60) {
  const term = query.trim().toLocaleLowerCase();
  const matches = [...graph.nodes.values()].filter(n => `${n.display_name} ${n.qualified_name} ${n.node_type}`.toLocaleLowerCase().includes(term));
  matches.sort((a,b) => a.display_name.localeCompare(b.display_name) || a.node_id.localeCompare(b.node_id));
  return {items: matches.slice(0,limit), total: matches.length};
}

export function expand(graph, visible, id, types, limit = 80) {
  const result = new Set(visible);
  if (!graph.nodes.has(id)) return {ids: result, omitted: 0};
  result.add(id);
  const omitted = new Set();
  for (const edge of graph.adjacency.get(id)) {
    if (!types.has(edge.edge_type)) continue;
    const other = edge.from_node_id === id ? edge.to_node_id : edge.from_node_id;
    if (result.has(other)) continue;
    if (result.size >= limit) { omitted.add(other); continue; }
    result.add(other);
  }
  return {ids: result, omitted: omitted.size};
}

export function visibleEdges(graph, ids, types) {
  return graph.edges.filter(e => ids.has(e.from_node_id) && ids.has(e.to_node_id) && types.has(e.edge_type)).slice(0,400);
}

export function layout(graph, ids, root, types) {
  const depth = new Map([[root,0]]), queue = [root];
  for (let i=0;i<queue.length;i++) {
    for (const edge of graph.adjacency.get(queue[i]) || []) {
      if (!types.has(edge.edge_type)) continue;
      const other = edge.from_node_id === queue[i] ? edge.to_node_id : edge.from_node_id;
      if (ids.has(other) && !depth.has(other)) { depth.set(other,depth.get(queue[i])+1); queue.push(other); }
    }
  }
  const groups = new Map();
  for (const id of ids) { const level=depth.get(id) ?? 1; if(!groups.has(level))groups.set(level,[]); groups.get(level).push(id); }
  const result = new Map();
  for (const [level,group] of groups) group.sort().forEach((id,i)=>result.set(id,{x:level*340,y:(i-(group.length-1)/2)*110}));
  return result;
}
