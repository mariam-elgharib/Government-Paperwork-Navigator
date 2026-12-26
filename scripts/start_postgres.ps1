param(
    [ValidateSet("start", "stop", "status")]
    [string]$Action = "start",
    [string]$PgRoot = "C:\Users\HP\local\pgsql_install",
    [string]$DbName = "egypt_navigator"
)

$PgBin = Join-Path $PgRoot "pgsql\bin"
$PgData = Join-Path $PgRoot "data"
$PgLog = Join-Path $PgRoot "postgres.log"

if (-not (Test-Path "$PgBin\pg_ctl.exe")) {
    Write-Error "PostgreSQL binaries not found at $PgBin"
    exit 1
}

switch ($Action) {
    "status" {
        & "$PgBin\pg_ctl.exe" -D $PgData status
    }
    "stop" {
        & "$PgBin\pg_ctl.exe" -D $PgData stop -m fast
    }
    "start" {
        if (-not (Test-Path "$PgData\PG_VERSION")) {
            & "$PgBin\initdb.exe" -D $PgData -U postgres --auth=trust -E UTF8 --no-locale
        }
        $status = & "$PgBin\pg_ctl.exe" -D $PgData status 2>&1
        if ($LASTEXITCODE -ne 0) {
            & "$PgBin\pg_ctl.exe" -D $PgData -l $PgLog -o "-p 5432" start
            Start-Sleep -Seconds 2
        }
        & "$PgBin\pg_isready.exe" -h 127.0.0.1 -p 5432 -U postgres
        $exists = & "$PgBin\psql.exe" -h 127.0.0.1 -p 5432 -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$DbName'"
        if ("$exists".Trim() -ne "1") {
            & "$PgBin\createdb.exe" -h 127.0.0.1 -p 5432 -U postgres $DbName
            Write-Output "Created database: $DbName"
        } else {
            Write-Output "Database already exists: $DbName"
        }
    }
}
