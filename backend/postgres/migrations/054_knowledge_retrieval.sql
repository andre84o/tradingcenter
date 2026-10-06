create index if not exists
  knowledge_items_lineage_created_idx
  on public.knowledge_items(lineage, created_at desc)
  where lineage is not null;
