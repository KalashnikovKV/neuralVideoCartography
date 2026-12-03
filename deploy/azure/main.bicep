// The Azure environment of NVC Maps in one resource group: the VM that runs the compose stack,
// its network and firewall, the Key Vault that holds the server's secrets and the storage
// account that keeps database backups. The VM reaches the vault and the storage with its own
// managed identity, and each role is given on one resource only.
//
//   deploy/azure/server.sh plan        what would change (az deployment group what-if)
//   deploy/azure/server.sh provision   create or update everything below
//
// Incremental: resources not named here are left alone. Names of the existing resources are the
// ones `az vm create` gave them, so the template describes the running environment as it is.

targetScope = 'resourceGroup'

@description('Region; the student subscription allows polandcentral, swedencentral, germanywestcentral, norwayeast and spaincentral')
param location string = resourceGroup().location

@description('Prefix of the resource names, also the DNS label: <name>.<region>.cloudapp.azure.com')
param name string = 'nvc-maps'

@description('2 vCPU, 4 GB of memory; cloud-init adds 2 GB of swap for the builds')
param vmSize string = 'Standard_B2als_v2'

@description('The admin user; cloud-init.yaml adds the user nvc to the docker group: change both together')
param adminUsername string = 'nvc'

@description('The owner\'s public SSH key (~/.ssh/nvc_maps_azure.pub); there is no password login')
param sshPublicKey string

@description('The only address allowed to SSH; server.sh renews it with the owner\'s current address')
param sshSourceAddress string

@description('Object id of the person who provisions: may write the secrets of the vault')
param ownerObjectId string

@description('Name of the OS disk; the existing VM keeps the name Azure gave it')
param osDiskName string

@description('Database backups older than this are deleted')
param backupRetentionDays int = 30

var tags = { project: name }
var vaultName = 'kv-nvcmaps-${take(uniqueString(resourceGroup().id), 8)}'
var storageName = 'stnvcmaps${take(uniqueString(resourceGroup().id), 10)}'
var backupContainer = 'db-backups'

// Built-in roles, each given on one resource only.
var roles = {
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  keyVaultSecretsOfficer: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
  storageBlobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
}

// --- Network: HTTP and HTTPS from anywhere, SSH from the owner only ----------------------------

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${name}NSG'
  location: location
  tags: tags
  properties: {
    securityRules: [
      {
        name: 'ssh-from-owner'
        properties: {
          priority: 100
          access: 'Allow'
          direction: 'Inbound'
          protocol: 'Tcp'
          sourceAddressPrefix: '${sshSourceAddress}/32'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: '22'
        }
      }
      {
        name: 'web'
        properties: {
          priority: 110
          access: 'Allow'
          direction: 'Inbound'
          protocol: 'Tcp'
          sourceAddressPrefix: 'Internet'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRanges: ['80', '443']
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${name}VNET'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.0.0.0/16'] }
    subnets: [
      {
        name: '${name}Subnet'
        properties: { addressPrefix: '10.0.0.0/24' }
      }
    ]
  }
}

resource publicIp 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: '${name}PublicIP'
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: {
    publicIPAllocationMethod: 'Static'
    publicIPAddressVersion: 'IPv4'
    dnsSettings: { domainNameLabel: name }
  }
}

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: '${name}VMNic'
  location: location
  tags: tags
  properties: {
    networkSecurityGroup: { id: nsg.id }
    ipConfigurations: [
      {
        name: 'ipconfig${name}'
        properties: {
          privateIPAllocationMethod: 'Dynamic'
          subnet: { id: vnet.properties.subnets[0].id }
          publicIPAddress: { id: publicIp.id }
        }
      }
    ]
  }
}

// --- The server: Ubuntu 24.04 with Docker, set up by cloud-init on the first boot -------------

resource vm 'Microsoft.Compute/virtualMachines@2024-07-01' = {
  name: name
  location: location
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: {
    hardwareProfile: { vmSize: vmSize }
    osProfile: {
      computerName: name
      adminUsername: adminUsername
      customData: loadFileAsBase64('cloud-init.yaml')
      linuxConfiguration: {
        disablePasswordAuthentication: true
        provisionVMAgent: true
        ssh: {
          publicKeys: [
            {
              path: '/home/${adminUsername}/.ssh/authorized_keys'
              // As `az vm create` stored it: the key file with its line end.
              keyData: '${trim(sshPublicKey)}\n'
            }
          ]
        }
      }
    }
    storageProfile: {
      imageReference: {
        publisher: 'Canonical'
        offer: 'ubuntu-24_04-lts'
        sku: 'server'
        version: 'latest'
      }
      osDisk: {
        name: osDiskName
        createOption: 'FromImage'
        caching: 'ReadWrite'
        diskSizeGB: 32
        managedDisk: { storageAccountType: 'StandardSSD_LRS' }
      }
    }
    networkProfile: { networkInterfaces: [{ id: nic.id }] }
  }
}

// --- Secrets: Key Vault with Azure RBAC, read by the VM, written by the owner ------------------

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: vaultName
  location: location
  tags: tags
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    // A deleted vault cannot be purged before those 7 days: secrets cannot be lost at once.
    enablePurgeProtection: true
    publicNetworkAccess: 'Enabled'
  }
}

resource vmReadsSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, vm.id, roles.keyVaultSecretsUser)
  scope: vault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsUser)
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource ownerWritesSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, ownerObjectId, roles.keyVaultSecretsOfficer)
  scope: vault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsOfficer)
    principalId: ownerObjectId
    principalType: 'User'
  }
}

// --- Backups: a private container, Entra ID only (no account keys), old dumps deleted ----------

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    accessTier: 'Hot'
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    publicNetworkAccess: 'Enabled'
  }
}

// Deleted or overwritten backups stay recoverable for 14 days: the VM's identity may write and
// delete in the container, so code that took over the VM still could not erase them for good.
resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    deleteRetentionPolicy: { enabled: true, days: 14, allowPermanentDelete: false }
    containerDeleteRetentionPolicy: { enabled: true, days: 14 }
  }
}

resource backups 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: backupContainer
  properties: { publicAccess: 'None' }
}

resource backupLifecycle 'Microsoft.Storage/storageAccounts/managementPolicies@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    policy: {
      rules: [
        {
          name: 'delete-old-backups'
          enabled: true
          type: 'Lifecycle'
          definition: {
            filters: { blobTypes: ['blockBlob'], prefixMatch: ['${backupContainer}/'] }
            actions: { baseBlob: { delete: { daysAfterModificationGreaterThan: backupRetentionDays } } }
          }
        }
      ]
    }
  }
}

resource vmWritesBackups 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(backups.id, vm.id, roles.storageBlobDataContributor)
  scope: backups
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.storageBlobDataContributor)
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

output fqdn string = publicIp.properties.dnsSettings.fqdn
output vaultName string = vault.name
output storageName string = storage.name
output backupContainer string = backupContainer
