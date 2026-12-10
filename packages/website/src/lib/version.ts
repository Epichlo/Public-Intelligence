/**
 * The release this site belongs to. `site-footer.test.tsx` fails when it differs
 * from `package.json`, so a release bump cannot leave the footer behind.
 *
 * A constant rather than an import of package.json: the credential-boundary check
 * walks every import from the client bundle and fails closed on a JSON one.
 */
export const SITE_VERSION = "1.1.0";
