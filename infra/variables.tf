variable "namespace" {
  description = "A Helm release névtere."
  type        = string
  default     = "staging"
}

variable "release_name" {
  description = "A Helm release neve."
  type        = string
  default     = "kepmuhely"
}

variable "image_repository" {
  description = "A telepítendő image neve (a helyi build: kepmuhely)."
  type        = string
  default     = "kepmuhely"
}

variable "image_tag" {
  description = "A telepítendő image tagje; a kind klaszterbe előbb be kell tölteni."
  type        = string
  default     = "local"
}

variable "node_port" {
  description = "A NodePort, amelyet a kind a host 18080-as portjára térképez."
  type        = number
  default     = 30080
}

variable "storage_size" {
  description = "A /data PVC mérete."
  type        = string
  default     = "1Gi"
}

variable "processing_delay_ms" {
  description = "Mesterséges feldolgozási késleltetés a helyreállítási gyakorlathoz."
  type        = number
  default     = 1500
}
