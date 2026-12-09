// The Great Tomb: the single VM that hosts every Nazarick service (ADR 0004).
// Deploy into a resource group with `az deployment group create` (docs/runbook/great-tomb-migration.md).
// Moved from nazarick-treasury's infra/azure/main.bicep; resource names now come from `name`.
// Azure cannot rename these resources: changing `name` on an existing deployment creates a
// second VM, IP and network next to the first one. Plan that as a migration, never as an edit.

@description('Azure region for all resources. Defaults to the resource group location.')
param location string = resourceGroup().location

@description('Base name for every resource (vm-<name>, vnet-<name>, ...) and the VM hostname.')
@minLength(3)
@maxLength(24)
param name string = 'great-tomb'

@description('VM size. Standard_B2s: 2 vCPU, 4 GiB RAM (treasury ~150 MiB, Sebas ~600 MiB idle plus its RAM disk).')
param vmSize string = 'Standard_B2s'

@description('OS disk size in GiB. The Sebas image alone is ~5 GB and is built on the host.')
@minValue(30)
param osDiskSizeGB int = 64

@description('Non-root SSH admin username on the VM (Ainz Ooal Gown, ruler of the Tomb).')
param adminUsername string = 'ainz'

@description('SSH public key (ed25519/RSA) installed for adminUsername.')
param sshPublicKey string

@description('Optional CIDR allowed to reach TCP 22 (e.g. 203.0.113.10/32). Empty string closes SSH on the NSG.')
param sshAllowedCidr string = ''

@description('''Resource ID of an existing public IP to attach instead of creating pip-<name>. Set it to
the production IP (pip-treasury, which DNS points at) once it has been swapped onto this VM, and
keep it set: a later deployment without it would attach pip-<name> again and take the site off
its address. This template never creates, changes or deletes that IP.''')
param existingPublicIpId string = ''

var useExistingPublicIp = !empty(existingPublicIpId)

var baseRules = [
  {
    name: 'allow-http'
    properties: {
      priority: 100
      direction: 'Inbound'
      access: 'Allow'
      protocol: 'Tcp'
      sourceAddressPrefix: 'Internet'
      sourcePortRange: '*'
      destinationAddressPrefix: '*'
      destinationPortRange: '80'
    }
  }
  {
    name: 'allow-https'
    properties: {
      priority: 110
      direction: 'Inbound'
      access: 'Allow'
      protocol: 'Tcp'
      sourceAddressPrefix: 'Internet'
      sourcePortRange: '*'
      destinationAddressPrefix: '*'
      destinationPortRange: '443'
    }
  }
]

var sshRule = {
  name: 'allow-ssh'
  properties: {
    priority: 120
    direction: 'Inbound'
    access: 'Allow'
    protocol: 'Tcp'
    sourceAddressPrefix: sshAllowedCidr
    sourcePortRange: '*'
    destinationAddressPrefix: '*'
    destinationPortRange: '22'
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-01-01' = {
  name: 'vnet-${name}'
  location: location
  properties: {
    addressSpace: {
      addressPrefixes: [
        '10.20.0.0/16'
      ]
    }
    subnets: [
      {
        name: 'snet-${name}'
        properties: {
          addressPrefix: '10.20.1.0/24'
        }
      }
    ]
  }
}

// Only while the VM has no production IP yet (setup, rehearsal); see existingPublicIpId.
resource pip 'Microsoft.Network/publicIPAddresses@2024-01-01' = if (!useExistingPublicIp) {
  name: 'pip-${name}'
  location: location
  sku: {
    name: 'Standard'
  }
  properties: {
    publicIPAllocationMethod: 'Static'
  }
}

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-01-01' = {
  name: 'nsg-${name}'
  location: location
  properties: {
    securityRules: concat(baseRules, !empty(sshAllowedCidr) ? [sshRule] : [])
  }
}

resource nic 'Microsoft.Network/networkInterfaces@2024-01-01' = {
  name: 'nic-${name}'
  location: location
  properties: {
    networkSecurityGroup: {
      id: nsg.id
    }
    ipConfigurations: [
      {
        name: 'ipconfig1'
        properties: {
          privateIPAllocationMethod: 'Dynamic'
          publicIPAddress: {
            id: useExistingPublicIp ? existingPublicIpId : pip.id
          }
          subnet: {
            id: vnet.properties.subnets[0].id
          }
        }
      }
    ]
  }
}

resource vm 'Microsoft.Compute/virtualMachines@2024-03-01' = {
  name: 'vm-${name}'
  location: location
  properties: {
    hardwareProfile: {
      vmSize: vmSize
    }
    storageProfile: {
      imageReference: {
        publisher: 'Canonical'
        offer: 'ubuntu-24_04-lts'
        sku: 'server'
        version: 'latest'
      }
      osDisk: {
        name: 'osdisk-${name}'
        createOption: 'FromImage'
        diskSizeGB: osDiskSizeGB
        deleteOption: 'Delete'
        managedDisk: {
          storageAccountType: 'StandardSSD_LRS'
        }
      }
    }
    osProfile: {
      computerName: name
      adminUsername: adminUsername
      linuxConfiguration: {
        disablePasswordAuthentication: true
        ssh: {
          publicKeys: [
            {
              path: '/home/${adminUsername}/.ssh/authorized_keys'
              keyData: sshPublicKey
            }
          ]
        }
      }
    }
    networkProfile: {
      networkInterfaces: [
        {
          id: nic.id
          properties: {
            deleteOption: 'Delete'
          }
        }
      ]
    }
  }
}

// With existingPublicIpId set, read the address with `az network public-ip show --ids <id>`.
output publicIp string = useExistingPublicIp ? '' : pip!.properties.ipAddress
