// Build-time metadata for both Nginx image targets; no runtime templating required.
import { writeFileSync } from 'node:fs';
const version = process.env.APP_VERSION || '';
if (version && !/^[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}$/.test(version)) {
  throw new Error('APP_VERSION must be a safe release identifier');
}
const environment = process.env.DATALENS_ENVIRONMENT || 'production';
if (!['production', 'staging', 'development', 'test'].includes(environment)) {
  throw new Error('Invalid DATALENS_ENVIRONMENT');
}
writeFileSync(process.argv[2] || '/app/logging-metadata.conf',
  `map $host $datalens_version { default ${JSON.stringify(version)}; }\n` +
  `map $host $datalens_environment { default '${environment}'; }\n`);
