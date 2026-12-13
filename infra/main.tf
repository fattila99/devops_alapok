# A klasztert a helyi tesztkörnyezet bootstrap szkriptje hozza létre
# (scripts/deploy-kind.sh), mert a kind egy helyi teszt-eszköz, nem éles
# infrastruktúra. A telepítés kívánt állapotát (namespace + Helm release) már ez
# a modul írja le, így a kiadás deklaratívan, OpenTofuval kezelhető.
#
# A kubeconfig a modul könyvtárában lévő fájl, hogy a futtatás ne függjön a
# felhasználói profil elérési útjától; a deploy-kind.sh exportálja ide.
provider "kubernetes" {
  config_path = local.kubeconfig_path
}

provider "helm" {
  kubernetes {
    config_path = local.kubeconfig_path
  }
}

locals {
  kubeconfig_path = abspath("${path.module}/kubeconfig")
  chart_path      = abspath("${path.module}/../deploy/helm/kepmuhely")

  chart_values = {
    image = {
      repository = var.image_repository
      tag        = var.image_tag
    }
    service = {
      type     = "NodePort"
      nodePort = var.node_port
    }
    config = {
      processingDelayMs = var.processing_delay_ms
    }
    persistence = {
      size = var.storage_size
    }
  }
}

resource "kubernetes_namespace" "this" {
  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of"    = "kepmuhely"
      "app.kubernetes.io/managed-by" = "opentofu"
    }
  }
}

resource "helm_release" "kepmuhely" {
  name      = var.release_name
  namespace = kubernetes_namespace.this.metadata[0].name
  chart     = local.chart_path

  values = [yamlencode(local.chart_values)]

  wait    = true
  atomic  = true
  timeout = 300

  depends_on = [kubernetes_namespace.this]
}
