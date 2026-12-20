-- The order queue becomes a forum: each order gets its own post (a thread) with a tag for its step.
ALTER TABLE orders ADD COLUMN queue_thread_id INTEGER;
