# Nextcloud Application Management

## Ownership model

The homelab deliberately separates Nextcloud's server code from third-party application code:

| Component | Owner | Update mechanism |
| --- | --- | --- |
| Nextcloud server/core | NixOS | Update the pinned Nextcloud package in `modules/nextcloud.nix`, then deploy the NixOS configuration |
| PHP, Nginx, PostgreSQL, Redis, service integration | NixOS | NixOS configuration and package updates |
| Third-party Nextcloud apps | Nextcloud administrator | Install and update through the Nextcloud Apps administration interface |
| User files and application state | Persistent storage | Nextcloud and the configured backup lifecycle |

The Nextcloud server package is immutable in the Nix store. The web updater is not the mechanism for updating the Nextcloud server; server upgrades are performed through NixOS.

Third-party apps use Nextcloud's persistent, writable App Store directory at `/var/lib/nextcloud/store-apps`. The App Store is enabled in the NixOS configuration.

The `services.nextcloud.extraApps` option is intentionally empty. Do not declare an app in `extraApps` while also making it available through the writable App Store path. NixOS exposes `extraApps` and App Store applications through separate app paths. If the same app ID exists in both paths, PHP can load both copies and fail with duplicate Composer autoloader class declarations.

This is why the App Store is enabled while Nix-managed third-party app packages are not used. NixOS still owns the Nextcloud server and its surrounding services; the administrator owns the lifecycle of third-party app code.

## Installing and updating apps

Use the Nextcloud administration interface to install, enable, disable, and update third-party apps.

Before updating an app:

1. Check that the app declares compatibility with the installed Nextcloud server version.
2. Confirm that the latest Nextcloud backup completed successfully.
3. Apply the update through the Apps interface.
4. Check the Nextcloud administration overview and application logs afterward.

App updates execute application code and may run database migrations. Keep the instance in maintenance mode while recovering from a failed update. Do not manually disable maintenance mode while `nextcloud-occ status` reports `needsDbUpgrade: true`.

Do not use the Nextcloud web updater to update the server itself. Change the pinned server package in NixOS and deploy it through the normal NixOS workflow.

## Backups

The Nextcloud Restic backup includes:

- `services.nextcloud.home`, which contains configuration and the writable App Store application files;
- the Nextcloud data directory;
- a PostgreSQL custom-format database dump.

The application files and database dump must be restored from the same snapshot. The database records application versions and migration state; restoring only the app directory or only the database can leave the installation inconsistent.

## Migrating from Nix-managed third-party apps

When changing an existing installation from `extraApps` to App Store management, do not simply remove the apps from the NixOS configuration. The active Nix store paths will disappear from Nextcloud's configured app paths after the change, while the database may still record those apps as installed and enabled.

Perform this migration with Nextcloud in maintenance mode and after creating a fresh, successful backup.

For every app currently declared in `services.nextcloud.extraApps`:

1. Read its database-recorded version:

   ```bash
   sudo nextcloud-occ config:app:get <app-id> installed_version
   ```

2. Resolve the active application directory:

   ```bash
   sudo nextcloud-occ app:getpath <app-id>
   ```

3. Inspect the source app's `appinfo/info.xml` and confirm its version matches the database-recorded version. If they do not match, stop and resolve the version mismatch before copying.

4. Copy the application directory into the persistent App Store path. Do not overwrite an existing directory without first comparing its version and contents:

   ```bash
   app=<app-id>
   source="$(sudo nextcloud-occ app:getpath "$app")"
   destination="/var/lib/nextcloud/store-apps/$app"

   test -d "$source"
   test ! -e "$destination" || {
     echo "Destination already exists; inspect it before proceeding: $destination" >&2
     exit 1
   }

   sudo cp -aL "$source" "$destination"
   sudo chown -R nextcloud:nextcloud "$destination"
   sudo chmod -R u+rwX "$destination"
   ```

5. Repeat for every Nix-managed third-party app. Verify that each enabled app has one active application directory and that each copied app version matches its recorded database version.
6. Remove the app entries from `services.nextcloud.extraApps`, keep `appstoreEnable = true`, and deploy the NixOS configuration.
7. Run the Nextcloud upgrade procedure and verify `nextcloud-occ status --output=json`, `nextcloud-occ app:list`, and the application paths before ending maintenance mode.

If an App Store directory already exists for an app, do not overwrite it blindly. Compare its version with the database-recorded version and decide which application code corresponds to the database state.

For a failed migration or update, restore the Nextcloud home directory, data directory, and PostgreSQL dump together from one known-good Restic snapshot. Follow the repository's backup and disaster-recovery procedures rather than attempting to reverse application migrations manually.
