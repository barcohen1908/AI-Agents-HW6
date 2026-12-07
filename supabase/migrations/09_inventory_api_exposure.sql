-- Explicitly override the hosted Data API schema list. Keep public and both
-- inventory storage schemas outside the PostgREST API.
ALTER ROLE authenticator SET pgrst.db_schemas = 'inventory_api';
NOTIFY pgrst, 'reload config';
NOTIFY pgrst, 'reload schema';
