output "namespace" {
  description = "A Helm release névtere."
  value       = var.namespace
}

output "release_name" {
  description = "A Helm release neve."
  value       = var.release_name
}

output "base_url" {
  description = "A szolgáltatás helyi URL-je (kind portmapping, NodePort)."
  value       = "http://127.0.0.1:28080"
}

output "release_status" {
  description = "A Helm release állapota."
  value       = helm_release.kepmuhely.status
}
