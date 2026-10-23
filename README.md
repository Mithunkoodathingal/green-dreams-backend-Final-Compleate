# Green Dreams Waste Management LLP — Django backend (Phase 1)

A fresh Django 5.2 + Django REST Framework project that serves the Green Dreams staff app and public website.

**Included:** staff sign-in, roles, Panchayaths, wards, routes, agents, Panchayath Users, customers with QR cards, collections and invoices, manual payments, customer ledgers, reports and CSV exports, settings, an audit log, offline sync, and public enquiry and collection-request forms.

**Not included in Phase 1 (on purpose):** collection photo and GPS verification, online payment gateways such as Razorpay, automatic WhatsApp sending (the app's click-to-chat button still works), password-reset emails, and EPR.

## Quick start (local or LAN)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env        # then edit values
set -a && source .env && set +a                          # Windows: set the variables manually
python manage.py migrate
python manage.py createsuperuser                         # becomes a Super Admin (role SA)
python manage.py test                                    # 30 tests
python manage.py runserver 0.0.0.0:8000
```

Then sign in at `/admin/` and add the starting data:
1. **Settings**: set CGST/SGST (default 9% + 9%) and the default rate per kg. Collections are refused until a rate exists.
2. **Categories** and **Brands**: add the waste items your team records.
3. **Panchayaths → Wards → Routes**: assign each route to a collection agent.
4. **Users**: Managers, Collection Agents and Panchayath Users. A Panchayath User must have a Panchayath assigned.

Point the frontend at the server with `VITE_DJANGO_API_URL=http://<server-ip>:8000`. Do not add `/api`.

## Cookies across domains
If the frontend and the API run on different sites (for example the published `*.lovable.app` site and your API domain), browsers only send the sign-in cookie over **HTTPS** with `COOKIE_SAMESITE=None` and `COOKIE_SECURE=true`. Also list the frontend address in both `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS`. A plain-HTTP LAN address only works when the frontend is also served from that same LAN address.

## Roles (enforced on the server)
| Role | Code | Can see | Can do |
|---|---|---|---|
| Super Admin | SA | Everything | Everything, including settings, agent accounts and Panchayath User accounts |
| Manager | M | Everything | Customers, routes, masters, collections, payments, exports. Can view Panchayath Users. |
| Collection Agent | A | Their assigned routes, the customers on them, and their own collections and payments | Register customers on their own routes, record collections and payments, export today's collections |
| Panchayath User | P | Their assigned Panchayath only | View only, including customer finances. No exports. |

Accounts with an unknown role are refused. Roles can't be changed through ordinary API edits.

## API (all under `/api/`, session cookie + `X-CSRFToken`)
| Path | Methods | Notes |
|---|---|---|
| `health/` | GET | public |
| `auth/csrf/`, `auth/login/`, `auth/me/`, `auth/logout/` | | login returns `{id,name,role,expiresAt,agentId?,panchayathId?}`; logout 204 |
| `workspace/` | GET | full scoped `StoreData` (customers, collections, payments, panchayathUsers, audit, masters, settings) + optional `blocked` |
| `panchayaths/`, `wards/` (`?panchayath=`) | GET POST, `<id>/` GET PATCH | delete disabled — deactivate instead |
| `routes/`, `categories/`, `brands/`, `rates/` | GET POST, `<id>/` PATCH | writes SA/M |
| `agents/`, `panchayath-users/` | GET POST, `<id>/` PATCH | writes SA only |
| `customers/` (`?search=`) | GET POST | `<id>/` GET PATCH, `<id>/reissue-qr/` POST, `<id>/ledger/` GET |
| `customers/qr-lookup/?token=gd:household:GD-QR-…` | GET | scoped |
| `collections/` | GET POST | `Idempotency-Key` header = clientId; totals computed by the server; replay returns 200 with the same invoice |
| `collections/<id>/`, `invoices/<id>/` | GET | invoice detail with balance and payments |
| `payments/` | GET POST | `Idempotency-Key` = payment id; amount ≤ outstanding; non-cash needs a reference |
| `sync/` | POST | `{collections:[…], payments:[…]}` → status per record: created / duplicate / error |
| `settings/` | GET, PATCH (SA) | `{cgst,sgst,rate,distance}` |
| `audit/`, `enquiries/` | GET (SA/M) | |
| `reports/summary/`, `exports/collections.csv` | GET | filters: `from,to` (YYYY-MM-DD), `panchayath,ward,route,agent,customer` |
| `exports/customers.csv`, `exports/ledger/<customer>.csv` | GET | |
| `public/enquiries/`, `public/collection-requests/` | POST | public, rate-limited; a submission doesn't confirm a pickup |

## Business rules
- Each customer belongs to one Panchayath and one ward inside it, and their route must cover that ward.
- Customer IDs are `GD-1001…`. Invoices are `GD-INV-<year>-00001…`. QR cards hold only a random token.
- Each line is rounded first (weight × rate). Then CGST and SGST are worked out on the gross amount, matching the app.
- A line's rate must be one of the approved rates or the default rate.
- Offline collections may be back-dated up to 7 days.
- Collections keep the Panchayath, ward, route and agent from the day of pickup, so later reassignment doesn't rewrite history.
- Invoices and payments are read-only in the admin. Corrections need a cancellation workflow, which isn't built yet.


=================================================================
    # Green Dreams: Super Admin-only geography editing
================================================================= 


Based on backend revision 84fd1c3a916498fc92f5c4f7e15c57ec8069a2b4.

## Install
1. Back up your existing geography/views.py. Compare if your local version has additional changes.
2. Copy geography/views.py and geography/test_editing.py into the matching paths in your Django repository.
3. Run: python manage.py test geography.test_editing
4. Restart Django. Update your local frontend from this Lovable project and hard-refresh the browser.

No schema migration or URL change is required: the existing router already exposes PATCH /api/panchayaths/<uuid>/ and PATCH /api/wards/<uuid>/.

The new permission uses the existing SuperAdminOnly (application role SA), not the Django is_superuser flag. Both PUT and PATCH are restricted. Read/create permissions are unchanged. Ward moves are blocked when customers or routes reference the ward; unused wards can move to an active Panchayath. Serializer validation retains unique ward numbers within each Panchayath. IDs and invoice/collection snapshots are preserved.

Verified in an isolated checkout: 11 Django geography tests passed. This package does not include or alter the earlier tax-settings changes. The user's LAN server has not been modified.
