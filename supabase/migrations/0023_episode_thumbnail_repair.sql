-- Allow an eligible workspace owner to repair an existing Spreaker episode cover
-- without regenerating its script/audio or changing its publishing state.

alter table public.publishing_jobs
  drop constraint if exists publishing_jobs_job_type_check;

alter table public.publishing_jobs
  add constraint publishing_jobs_job_type_check
  check (job_type in ('generate_episode', 'publish_episode', 'repair_thumbnail'));

create or replace function public.request_episode_thumbnail_repair(p_episode_id uuid)
returns table(job_id uuid, already_queued boolean)
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_owner_id uuid;
  v_spreaker_episode_id text;
  v_job_id uuid;
begin
  v_owner_id := auth.uid();
  if v_owner_id is null then
    raise exception 'Authentication required';
  end if;

  if not exists (
    select 1
    from public.workspaces as w
    where w.owner_id = v_owner_id
      and w.plan in ('admin', 'lifetime')
  ) then
    raise exception 'Quick thumbnail repair is available only to Admin and permanent Lifetime accounts';
  end if;

  select e.spreaker_episode_id
    into v_spreaker_episode_id
    from public.episodes as e
    where e.id = p_episode_id
      and e.owner_id = v_owner_id;

  if not found then
    raise exception 'Episode not found in this workspace';
  end if;

  if coalesce(pg_catalog.btrim(v_spreaker_episode_id), '') = '' then
    raise exception 'This episode has no Spreaker episode ID and cannot have its thumbnail replaced';
  end if;

  -- Prevent double-clicks and simultaneous requests from creating duplicate repair jobs.
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended(v_owner_id::text || ':' || p_episode_id::text, 0)
  );

  select j.id
    into v_job_id
    from public.publishing_jobs as j
    where j.owner_id = v_owner_id
      and j.job_type = 'repair_thumbnail'
      and j.status in ('queued', 'processing')
      and j.payload->>'episode_id' = p_episode_id::text
    order by j.created_at desc
    limit 1;

  if v_job_id is not null then
    return query select v_job_id, true;
    return;
  end if;

  insert into public.publishing_jobs (
    owner_id, job_type, status, scheduled_at, payload
  ) values (
    v_owner_id,
    'repair_thumbnail',
    'queued',
    pg_catalog.now(),
    pg_catalog.jsonb_build_object('episode_id', p_episode_id::text)
  )
  returning id into v_job_id;

  return query select v_job_id, false;
end;
$$;

revoke all on function public.request_episode_thumbnail_repair(uuid) from public, anon;
grant execute on function public.request_episode_thumbnail_repair(uuid) to authenticated;

comment on function public.request_episode_thumbnail_repair(uuid) is
  'Queues an owner-checked Admin/Lifetime repair of only the thumbnail on an existing Spreaker episode; duplicate active requests return the existing job.';
