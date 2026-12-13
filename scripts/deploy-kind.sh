#!/usr/bin/env bash
# Helyi kind klaszter létrehozása és az image betöltése. A klaszter egy helyi
# teszt-eszköz; a telepítés kívánt állapotát az infra/ OpenTofu modul írja le.
#
# Használat:
#   bash scripts/deploy-kind.sh
#   cd infra && tofu init && tofu apply     # namespace + Helm release létrehozása
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

CLUSTER_NAME="${CLUSTER_NAME:-kepmuhely}"
IMAGE="${IMAGE:-kepmuhely:local}"

if kind get clusters 2>/dev/null | grep -qx "$CLUSTER_NAME"; then
    echo "A(z) $CLUSTER_NAME klaszter már létezik; image újratöltése."
else
    echo "kind klaszter létrehozása: $CLUSTER_NAME"
    kind create cluster --config deploy/kind/kind.yaml --wait 120s
fi

echo "Image építése: $IMAGE"
docker build -t "$IMAGE" .

echo "Image betöltése a klaszterbe"
kind load docker-image "$IMAGE" --name "$CLUSTER_NAME"

echo "Kubeconfig exportálása az OpenTofu modulnak: infra/kubeconfig"
kind export kubeconfig --name "$CLUSTER_NAME" --kubeconfig infra/kubeconfig

echo "Kész. Következő lépés: cd infra && tofu init && tofu apply"
