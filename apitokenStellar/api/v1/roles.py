ROLE_ADMIN = 'ROLE_ADMIN'
ROLE_USER = 'ROLE_USER'

# Effective back-office roles (OpenSpec `access-control`, tasks 9.1-9.4).
# The transport keeps `ROLE_ADMIN` in the token so every existing role check
# still works; the *effective* role is read from `users_admins.role` on each
# request, so a rescoped administrator does not have to wait for token expiry.
ROLE_SUPERADMIN = 'ROLE_SUPERADMIN'
ROLE_PROJECT_ADMIN = 'ROLE_PROJECT_ADMIN'
