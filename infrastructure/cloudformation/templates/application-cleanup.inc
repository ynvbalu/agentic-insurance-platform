              - Effect: Allow
                Action:
                  - ec2:DescribeSecurityGroupRules
                  - ecs:ListClusters
                  - ecs:ListServices
                  - ecs:ListTasks
                  - ecs:ListTaskDefinitions
                  - ecs:DescribeTaskDefinition
                  - application-autoscaling:DescribeScalableTargets
                  - application-autoscaling:DescribeScalingPolicies
                  - cloudwatch:DescribeAlarms
                  - elasticloadbalancing:DescribeRules
                  - cognito-idp:ListUserPools
                  - cognito-idp:DescribeUserPoolDomain
                  - bedrock-agentcore:ListAgentRuntimes
                  - bedrock-agentcore:ListWorkloadIdentities
                  - secretsmanager:ListSecrets
                Resource: '*'
              - Effect: Allow
                Action:
                  - cloudformation:DescribeStacks
                  - cloudformation:ListStackResources
                  - cloudformation:DescribeChangeSet
                  - cloudformation:DescribeStackEvents
                  - cloudformation:GetTemplate
                  - cloudformation:DeleteStack
                Resource:
                  - !Sub 'arn:aws:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/claims-demo-application-${RunId}/*'
                  - !Sub 'arn:aws:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/claims-demo-runtime-${RunId}/*'
                  - !Sub 'arn:aws:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/claims-demo-customer-${RunId}/*'
                  - !Sub 'arn:aws:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/claims-demo-adjuster-${RunId}/*'
              - Effect: Allow
                Action: [ecs:DescribeClusters, ecs:DeleteCluster]
                Resource: !Sub 'arn:aws:ecs:${AWS::Region}:${AWS::AccountId}:cluster/claims-demo-${RunId}'
              - Effect: Allow
                Action: [ecs:DescribeExpressGatewayService, ecs:DeleteExpressGatewayService, ecs:DescribeServices]
                Resource: !Sub 'arn:aws:ecs:${AWS::Region}:${AWS::AccountId}:service/claims-demo-${RunId}/claims-demo-${RunId}-*'
              - Effect: Allow
                Action: ecs:DescribeTasks
                Resource: !Sub 'arn:aws:ecs:${AWS::Region}:${AWS::AccountId}:task/claims-demo-${RunId}/*'
              - Effect: Allow
                Action: [ecs:DeregisterTaskDefinition, ecs:DeleteTaskDefinitions]
                Resource: !Sub 'arn:aws:ecs:${AWS::Region}:${AWS::AccountId}:task-definition/claims-demo-${RunId}-*'
              - Effect: Allow
                Action: [bedrock-agentcore:GetAgentRuntime, bedrock-agentcore:DeleteAgentRuntime, bedrock-agentcore:GetAgentRuntimeEndpoint, bedrock-agentcore:DeleteAgentRuntimeEndpoint]
                Resource: !Sub 'arn:aws:bedrock-agentcore:${AWS::Region}:${AWS::AccountId}:runtime/claims_${RunId}-*'
              - Effect: Allow
                Action: bedrock-agentcore:DeleteWorkloadIdentity
                Resource: !Sub 'arn:aws:bedrock-agentcore:${AWS::Region}:${AWS::AccountId}:workload-identity-directory/default/workload-identity/claims_${RunId}*'
              - Effect: Allow
                Action: [logs:ListTagsForResource, logs:DeleteLogGroup]
                Resource: !Sub 'arn:aws:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/bedrock-agentcore/runtimes/claims_${RunId}-*'
              - Effect: Allow
                Action: [secretsmanager:DescribeSecret, secretsmanager:DeleteSecret]
                Resource:
                  - !Sub 'arn:aws:secretsmanager:${AWS::Region}:${AWS::AccountId}:secret:claims-demo/${RunId}/mistral-??????'
                  # LANGFUSE_CLEANUP
              # Deleted pools have no RunId tag. Keep all mutations tag-scoped.
              - Effect: Allow
                Action: cognito-idp:DescribeUserPool
                Resource: !Sub 'arn:aws:cognito-idp:${AWS::Region}:${AWS::AccountId}:userpool/*'
              - Effect: Allow
                Action:
                  - cognito-idp:DeleteUserPool
                  - cognito-idp:DeleteUserPoolDomain
                  - cognito-idp:DeleteUserPoolClient
                  - cognito-idp:AdminDeleteUser
                  - cognito-idp:AdminRemoveUserFromGroup
                  - cognito-idp:AdminListGroupsForUser
                  - cognito-idp:GetGroup
                  - cognito-idp:DeleteGroup
                Resource: !Sub 'arn:aws:cognito-idp:${AWS::Region}:${AWS::AccountId}:userpool/*'
                Condition:
                  StringEquals: {'aws:ResourceTag/RunId': !Ref RunId}
              - Effect: Allow
                Action: [ecr:ListImages, ecr:ListTagsForResource, ecr:BatchDeleteImage, ecr:DeleteRepository]
                Resource:
                  - !Sub 'arn:aws:ecr:${AWS::Region}:${AWS::AccountId}:repository/claims-demo-${RunId}-portal'
                  - !Sub 'arn:aws:ecr:${AWS::Region}:${AWS::AccountId}:repository/claims-demo-${RunId}-runtime'
              - Effect: Allow
                Action: [iam:GetRole, iam:ListAttachedRolePolicies, iam:ListRolePolicies, iam:DeleteRolePolicy, iam:DetachRolePolicy, iam:DeleteRole, iam:TagRole, iam:UntagRole]
                Resource:
                  - !Sub 'arn:aws:iam::${AWS::AccountId}:role/claims-demo-${RunId}-infra'
                  - !Sub 'arn:aws:iam::${AWS::AccountId}:role/claims-demo-${RunId}-runtime'
                  - !Sub 'arn:aws:iam::${AWS::AccountId}:role/claims-demo-${RunId}-customer-*'
                  - !Sub 'arn:aws:iam::${AWS::AccountId}:role/claims-demo-${RunId}-adjuster-*'
