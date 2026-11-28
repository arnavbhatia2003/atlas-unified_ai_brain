-- WP-09, 28 November 2026. User approval (parent session, option 1): as supabase_admin, in one transaction, change the
-- owner of exactly these 5 tables, created empty or with the 29 moved originals by the schema.sql upgrade, so the backend's
-- startup DDL (app login postgres) can run. No other table and no data changes. Owned sequences and indexes follow the table.
-- Reverse: the same statements with OWNER TO supabase_admin.
begin;
alter table public.run_items owner to postgres;
alter table public.run_stages owner to postgres;
alter table public.document_originals owner to postgres;
alter table public.conversations owner to postgres;
alter table public.conversation_turns owner to postgres;
commit;
