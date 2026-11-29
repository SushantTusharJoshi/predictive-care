// A fixture is what the mocked API answers for one signed-in role: the account (GET /auth/me) and one
// fixed response per endpoint the pages call on load. Paths use :name for one path segment.
export type Route = { method: string; path: string; status?: number; body: unknown };

export type Fixture = {
  role: string;
  // null for the signed-out pages: no token in localStorage
  me: {
    username: string; role: string; name: string; demo: boolean; permissions: string[];
    visibility: { scope: string; view: string; field_groups: string[]; deidentified: boolean };
  } | null;
  routes: Route[];
};
