// Azure VM Backup of the Great Tomb (ADR 0006): the whole disk, daily. Separate from main.bicep on
// purpose, so deploying the SSH rule never touches backups and this never touches the network.
//
//   az deployment group what-if --resource-group rg-great-tomb --template-file backup.bicep
//
// The what-if must show only creations.

@description('Azure region; must be the VM\'s.')
param location string = resourceGroup().location

@description('The VM to protect (already deployed by main.bicep).')
param vmName string = 'vm-great-tomb'

var runTimes = ['2026-01-01T02:00:00Z'] // 02:00 in the policy's time zone; the date is ignored

resource vm 'Microsoft.Compute/virtualMachines@2024-03-01' existing = {
  name: vmName
}

resource vault 'Microsoft.RecoveryServices/vaults@2024-04-01' = {
  name: 'rsv-great-tomb'
  location: location
  sku: {
    name: 'RS0'
    tier: 'Standard'
  }
  properties: {
    publicNetworkAccess: 'Enabled'
  }
}

// Locally redundant: the other layers (R2, the owner's PC) are the off-Azure copies.
resource storage 'Microsoft.RecoveryServices/vaults/backupstorageconfig@2024-04-01' = {
  parent: vault
  name: 'vaultstorageconfig'
  properties: {
    storageModelType: 'LocallyRedundant'
  }
}

resource policy 'Microsoft.RecoveryServices/vaults/backupPolicies@2024-04-01' = {
  parent: vault
  name: 'daily-great-tomb'
  properties: {
    backupManagementType: 'AzureIaasVM'
    instantRpRetentionRangeInDays: 2
    timeZone: 'E. South America Standard Time'
    schedulePolicy: {
      schedulePolicyType: 'SimpleSchedulePolicy'
      scheduleRunFrequency: 'Daily'
      scheduleRunTimes: runTimes
    }
    retentionPolicy: {
      retentionPolicyType: 'LongTermRetentionPolicy'
      dailySchedule: {
        retentionTimes: runTimes
        retentionDuration: {
          count: 7
          durationType: 'Days'
        }
      }
      weeklySchedule: {
        daysOfTheWeek: ['Sunday']
        retentionTimes: runTimes
        retentionDuration: {
          count: 4
          durationType: 'Weeks'
        }
      }
    }
  }
}

resource protectedVm 'Microsoft.RecoveryServices/vaults/backupFabrics/protectionContainers/protectedItems@2024-04-01' = {
  name: '${vault.name}/Azure/iaasvmcontainer;iaasvmcontainerv2;${resourceGroup().name};${vmName}/vm;iaasvmcontainerv2;${resourceGroup().name};${vmName}'
  properties: {
    protectedItemType: 'Microsoft.Compute/virtualMachines'
    policyId: policy.id
    sourceResourceId: vm.id
  }
  dependsOn: [storage]
}
