output "instance_id" {
  description = "For Session Manager: aws ssm start-session --target <id>"
  value       = aws_instance.api.id
}

output "deploy_role_arn" {
  description = "Save it in GitHub: Settings > Secrets and variables > Actions > Variables > AWS_DEPLOY_ROLE_ARN"
  value       = aws_iam_role.deploy.arn
}

output "api_url" {
  description = "Interactive API docs. The public IP changes when the instance is stopped and started."
  value       = "http://${aws_instance.api.public_ip}:8010/docs"
}
