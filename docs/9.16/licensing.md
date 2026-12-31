# Licensing and pricing in 9.16

Choose by whose network you manage. Count devices across the whole installation.

| What you manage | License and price (USD) |
| --- | --- |
| Your own or affiliated networks, up to 250 devices | Community · Free |
| Your own or affiliated networks, 251 or more devices | Commercial · $499 once, unlimited devices |
| Customer networks, starting with the first customer | MSP · From $499 per year, unlimited devices |
| Offering TOD as a hosted service or subscriber portal | Not permitted on any plan |

Commercial includes 12 months of updates. You can keep using covered versions indefinitely. Renewing updates is optional and costs $149 a year. Renew after a gap and the year starts when you renew, with no back fees. Renew early and the new year starts when your existing coverage ends. Legacy Lifetime keys keep their original device allowance and lifetime updates.

## MSP plans

MSP Starter covers 10 customers for $499 a year. Professional covers 50 for $1,499 a year. Unlimited costs $2,999 a year. Extra customers cost $50 each per year until the next plan costs the same or less. Group sites belonging to one customer so they count once. Updates are included during the term. For example, 12 customers cost $599 a year. At 30 customers, Professional costs the same as Starter with 20 extras and covers up to 50. At 80 customers, Unlimited costs the same as Professional with 30 extras. About shows an estimate when you exceed your allowance. Request a replacement key to change capacity. TOD never charges you automatically.

Each active MSP plan includes individual accounts for up to two named IT staff per managed customer, restricted to that customer’s organization. The two accounts cover all sites combined. Your own staff do not use these seats.

ISPs and WISPs count their own equipment. Providing internet service alone does not make a subscriber a managed customer. Managing the subscriber’s network does. ISPs and WISPs cannot give subscribers access to TOD, even when access is free. No plan allows selling or offering hosted access under any brand.

See the [Additional Use Grant](../../LICENSE) for the terms governing this build.

In a production build, **Terms of Service** links to the full license (`/LICENSE.txt`) and third-party notices (`/third-party-licenses.txt`) on the same server. Both files are available offline.

## Email support

Commercial and MSP licenses include email support during the update coverage period. For help with installation, licensing or product defects, email [support@theotherdude.net](mailto:support@theotherdude.net). We aim to send a first reply within two business days. Resolution time depends on the issue. Network design, migrations and scheduled calls are available separately for a fee.

## Check coverage

Open **About** from the About link at the bottom of the expanded sidebar or **Settings → System → Version**. The grey reminder also links to About. **Dismiss for 24 hours** applies to the current account in this browser. It returns automatically on an open page if the issue persists. A different set of warnings appears immediately on the next status refresh. If browser storage is unavailable, dismissal lasts only in the open page. No key material is stored in the reminder.

Open **About → License**. A super admin can paste a key, replace it at renewal or remove it. A failed replacement leaves the previous key in place. Removal returns the installation to Community and preserves organization ownership.

TOD verifies the Ed25519 signature on your server. It never contacts a licensing service or sends key details to telemetry. The key is signed, not encrypted. Keep it out of logs and screenshots. The server stores it in system settings. Signed-in users can see the licensee, tier, dates and aggregate counts. Only super admins can list ownership or change it.

## Set ownership and group sites

In **About → License → Ownership and customer groups** do the following.

1. Use **Find organization** to narrow the list. Check **Owned** for each organization belonging to you or your affiliates. The internal audit organization is excluded automatically. Initially TOD selects the oldest non-system organization, breaking ties by ID.
2. Leave customer organizations unchecked. Each blank group counts separately. For multiple organizations belonging to one customer, choose **Assign group** on each and enter the same name or select an existing suggestion. For example, group East and West under Acme. Names ignore case and surrounding whitespace. Use unique names for unrelated businesses.
3. Choose **Save ownership and groups**. Saving includes changes hidden by the search and replaces the default, even if nothing is checked. New and empty organizations count separately until classified. Clear a shared name to separate a customer again. Grouping affects only licensing. Permissions, monitoring and tenant data stay separate.

## Assign client IT accounts

After upgrading through migration 067, review existing accounts. They initially retain internal status and access because TOD cannot infer a person's employer. A super admin should open **About → License**, verify ownership and give sites of the same customer the same customer group. Unrelated customers need separate groups. Grouping combines customer counts and the two-seat limit across sites. Each login still belongs to one organization.

1. Open the customer organization's **Users** list. It shows how many of the two Client IT accounts are active across that customer's sites. Select **Add User**. Enter the person's name and individual email address.
2. Use **Client IT** for the customer's staff. Choose Viewer or Operator. Only a super admin may designate internal MSP staff in a managed organization. Internal staff do not consume client seats.
3. For an existing viewer or operator, a super admin can select **Internal** beside the name and confirm the change. First change any client administrator to Viewer or Operator. Reclassification ends existing sessions. Review the affected people before changing ownership or merging customers.
4. Deactivate a departing person to release the seat. Reactivating them requires a free seat. Each account belongs to one organization. Two accounts across three sites still use both seats. Do not share logins.

The server checks the signed MSP term locally when creating, activating or reclassifying an active Client IT account. It rejects an expired or missing MSP license, a third active account, a group merge that would exceed two, or marking an organization with active client staff as owned. The billing limit on the number of managed customers remains advisory. Existing access and monitoring continue after expiry. The operator must renew or deactivate client access when the agreement ends.

API clients should send `client_it` explicitly in `POST /api/tenants/{tenant_id}/users` for managed customers. Use `PUT` on the user resource to change classification or active state. Administrators can read `GET /api/tenants/{tenant_id}/users/client-it` for aggregate usage or null when inapplicable. A seat conflict returns HTTP 409.

## When coverage changes

About explains overages, invalid keys, uncovered builds and expired MSP terms. Invalid keys show Community limits. Coverage includes the full end date. TOD compares the release date to the signed coverage date and checks annual terms against the server’s UTC date. Monitoring continues.
