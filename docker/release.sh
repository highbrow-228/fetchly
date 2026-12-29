#!/bin/sh
# Runs a published version of the stack on this host
#
#   docker/release.sh release <tag>    back up, migrate, restart, wait
#   docker/release.sh rollback <tag>   restart on an earlier image, no more
#
# The images are <IMAGE_PREFIX>fetchly-app:<tag> and
# <IMAGE_PREFIX>fetchly-bot-api:<tag>
# Migrations are never rolled back
# every migration must work with the code of the version before it
set -eu

mode=${1:-}
tag=${2:-}
step=""
previous=""
workers=1
changed=no
dump=""

setting() {
    # The environment wins over .env, as in compose
    value=$(printenv "$1" || true)
    if [ -z "$value" ] && [ -f .env ]; then
        value=$(sed -n "s/^$1=//p" .env | tail -n 1)
        case $value in
            # A quoted value ends at its closing quote
            \"*) value=$(printf '%s' "$value" | sed 's/^"\([^"]*\)".*/\1/') ;;
            \'*) value=$(printf '%s' "$value" | sed "s/^'\([^']*\)'.*/\1/") ;;
            # Compose takes " #" as the start of a comment
            *) value=$(printf '%s' "$value" | sed 's/[[:space:]]#.*//; s/[[:space:]]*$//') ;;
        esac
    fi
    echo "${value:-$2}"
}

begin() {
    step=$1
    echo "==> $step"
}

report() {
    code=$?
    # A wrong call has said what is wrong already
    if [ "$code" -eq 0 ] || [ -z "$step" ]; then
        return
    fi
    echo "FAILED at: $step" >&2
    if [ "$changed" = no ]; then
        echo "Nothing was changed, the services run as before" >&2
    elif [ "$mode" = release ] && [ -n "$previous" ]; then
        # fetchly-app or fetchly-app:latest is the image built by make up
        name=${previous##*/}
        case $name in
            *:*) old_tag=${name##*:} ;;
            *) old_tag=latest ;;
        esac
        echo "Roll back with: make rollback VERSION=$old_tag IMAGE_PREFIX=${previous%fetchly-app*}" >&2
        echo "The database stays migrated; $dump holds it as it was" >&2
    fi
}
trap report EXIT

ready() {
    # Asked from inside: the worker port is published on a range of host ports
    docker exec "$1" /app/.venv/bin/python -c \
        "import urllib.request as r; r.urlopen('http://127.0.0.1:$2/readyz', timeout=5)" \
        >/dev/null 2>&1
}

wait_until_ready() {
    gateway_port=$(setting GATEWAY_METRICS_PORT 19090)
    worker_port=$(setting WORKER_METRICS_PORT 19091)
    # The probes take time too, so the limit is a moment, not a count
    deadline=$(($(date +%s) + limit))

    while :; do
        pending=""
        gateways=0
        running=0
        for id in $(docker compose ps -q gateway); do
            gateways=$((gateways + 1))
            ready "$id" "$gateway_port" || pending="$pending gateway"
        done
        for id in $(docker compose ps -q worker); do
            running=$((running + 1))
            ready "$id" "$worker_port" || pending="$pending worker"
        done
        # A container that is not there cannot fail its probe
        [ "$gateways" -ge 1 ] || pending="$pending gateway(missing)"
        [ "$running" -ge "$workers" ] ||
            pending="$pending worker($running/$workers)"
        [ -z "$pending" ] && return 0

        if [ "$(date +%s)" -ge "$deadline" ]; then
            echo "not ready after ${limit}s:$pending" >&2
            return 1
        fi
        sleep 5
    done
}

seconds() {
    value=$(setting "$1" "$2")
    case $value in
        "" | *[!0-9]*)
            echo "$1 is not a whole number: $value" >&2
            exit 2
            ;;
    esac
    # The shell would read 08 as an octal number
    value=$(printf '%s' "$value" | sed 's/^0*//')
    echo "${value:-0}"
}

wait_until_published() {
    deadline=$(($(date +%s) + image_limit))
    told=no
    # The version workflow names the two images one after the other
    for image in "$app" "${IMAGE_PREFIX}fetchly-bot-api:${IMAGE_TAG}"; do
        until problem=$(docker manifest inspect "$image" 2>&1 >/dev/null); do
            if [ "$(date +%s)" -ge "$deadline" ]; then
                echo "$image is not published after ${image_limit}s" >&2
                echo "$problem" >&2
                return 1
            fi
            if [ "$told" = no ]; then
                echo "not there yet, GitHub may still be building it"
                echo "Ctrl-C is safe, nothing has changed here"
                told=yes
            fi
            sleep 15
        done
    done
}

restart() {
    # A plain `up` would bring a scaled worker back to one replica
    # stopped replicas count too
    workers=$(docker compose ps -a -q worker | wc -l)
    [ "$workers" -ge 1 ] || workers=1

    if [ "$mode" = rollback ]; then
        # Without the dependencies: `migrate` of an older image does not
        # know the current revision, fails and keeps the services down
        docker compose up -d --no-build --no-deps --scale "worker=$workers" \
            bot-api gateway worker
    else
        docker compose up -d --no-build --remove-orphans \
            --scale "worker=$workers"
    fi
}

case $mode in
    release | rollback) ;;
    *)
        echo "usage: $0 release|rollback <tag>" >&2
        exit 2
        ;;
esac
if [ -z "$tag" ]; then
    echo "VERSION is not set: make $mode VERSION=v1.2.0" >&2
    exit 2
fi

limit=$(seconds DEPLOY_READY_WAIT_SECONDS 300)
# GitHub builds both platforms of a commit in about 5 minutes
image_limit=$(seconds DEPLOY_IMAGE_WAIT_SECONDS 1800)

export IMAGE_TAG="$tag"
export IMAGE_PREFIX="${IMAGE_PREFIX:-}"
app="${IMAGE_PREFIX}fetchly-app:${IMAGE_TAG}"

running=$(docker compose ps -q gateway | head -n 1)
if [ -n "$running" ]; then
    previous=$(docker inspect --format '{{.Config.Image}}' "$running")
fi

if [ "$mode" = release ]; then
    begin "wait for $app to be published"
    wait_until_published
fi

begin "pull $app"
if [ "$mode" = rollback ] && docker image inspect "$app" >/dev/null 2>&1; then
    echo "already on this host"
else
    docker compose pull gateway bot-api
fi

if [ "$mode" = release ]; then
    begin "compare SHARED_DIR with the image"
    wanted=$(setting SHARED_DIR /var/lib/fetchly/shared)
    baked=$(docker image inspect --format '{{ index .Config.Labels "fetchly.shared-dir" }}' "$app")
    if [ "$baked" != "$wanted" ]; then
        echo "SHARED_DIR is $wanted here, the image was built for '$baked'" >&2
        echo "Build the images for this path (make up) or remove SHARED_DIR from .env" >&2
        exit 1
    fi

    begin "dump the database"
    # The dump holds links and chat ids, only the owner may read it
    umask 077
    mkdir -p backups
    chmod 700 backups
    dump="backups/fetchly-$(date -u +%Y%m%dT%H%M%SZ)-before-$tag.dump"
    # The variables are those of the container, hence the single quotes
    # shellcheck disable=SC2016
    docker compose exec -T postgres \
        sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' >"$dump"
    if ! [ -s "$dump" ]; then
        echo "$dump is empty" >&2
        exit 1
    fi
    # A dump cut short does not list, one without tables has no data lines
    if ! docker compose exec -T postgres pg_restore --list <"$dump" | grep -q "TABLE DATA"; then
        echo "$dump holds no table data" >&2
        exit 1
    fi
    echo "$dump, $(wc -c <"$dump") bytes"

    begin "apply the migrations"
    changed=yes
    docker compose run --rm migrate
fi

begin "restart the services"
changed=yes
restart

begin "wait for /readyz"
wait_until_ready

echo "==> $mode of $tag is done"
