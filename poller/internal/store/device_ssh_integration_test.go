package store_test

import (
	"context"
	"testing"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/stretchr/testify/require"
	"github.com/theotherdude-net/tod/poller/internal/store"
	"github.com/theotherdude-net/tod/poller/internal/testutil"
)

func TestDeviceSSHProfileLookup(t *testing.T) {
	if testing.Short() {
		t.Skip("requires PostgreSQL")
	}
	conn, cleanup := testutil.SetupPostgres(t)
	defer cleanup()
	ctx := context.Background()
	tenant := uuid.NewString()
	id := testutil.InsertTestDevice(t, conn, store.Device{TenantID: tenant, IPAddress: "192.0.2.4", APIPort: 8728, APISSLPort: 8729})
	pool, err := pgxpool.New(ctx, conn)
	require.NoError(t, err)
	defer pool.Close()
	profile := func(owner, kind, value string) string {
		t.Helper()
		var key string
		require.NoError(t, pool.QueryRow(ctx, `INSERT INTO credential_profiles
    (tenant_id,name,credential_type,encrypted_credentials_transit) VALUES ($1,$2,$3,$4)
    RETURNING id::text`, owner, value, kind, value).Scan(&key))
		return key
	}
	poll := profile(tenant, "routeros", "api")
	ssh := profile(tenant, "ssh_key", "ssh")
	foreign := profile(uuid.NewString(), "ssh_key", "other")
	ds, err := store.NewDeviceStore(ctx, conn)
	require.NoError(t, err)
	defer ds.Close()
	assign := func(key string) store.Device {
		t.Helper()
		_, err := pool.Exec(ctx, `UPDATE devices SET credential_profile_id=$1, ssh_credential_profile_id=$2 WHERE id=$3`, poll, key, id)
		require.NoError(t, err)
		d, err := ds.GetDevice(ctx, id)
		require.NoError(t, err)
		require.Equal(t, key, *d.SSHCredentialProfileID)
		require.Equal(t, "api", *d.ProfileEncryptedCredentialsTransit)
		return d
	}
	d := assign(ssh)
	require.Equal(t, "ssh", *d.SSHProfileEncryptedCredentialsTransit)
	fleet, err := ds.FetchDevices(ctx)
	require.NoError(t, err)
	require.Len(t, fleet, 1)
	require.Nil(t, fleet[0].SSHProfileEncryptedCredentialsTransit)
	require.Equal(t, "api", *fleet[0].ProfileEncryptedCredentialsTransit)
	// The minimal test schema permits old inconsistent rows. The lookup still checks both boundaries.
	require.Nil(t, assign(foreign).SSHProfileEncryptedCredentialsTransit)
	require.Nil(t, assign(poll).SSHProfileEncryptedCredentialsTransit)
}
