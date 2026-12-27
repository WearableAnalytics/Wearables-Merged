
# HospitalCase


## Properties

Name | Type
------------ | -------------
`hospitalCaseId` | string
`firstName` | string
`lastName` | string
`birthDate` | Date
`patientNumber` | string
`sex` | string

## Example

```typescript
import type { HospitalCase } from ''

// TODO: Update the object below with actual values
const example = {
  "hospitalCaseId": C-123456,
  "firstName": Max,
  "lastName": Mustermann,
  "birthDate": Tue Jan 01 01:00:00 CET 1980,
  "patientNumber": 900001,
  "sex": null,
} satisfies HospitalCase

console.log(example)

// Convert the instance to a JSON string
const exampleJSON: string = JSON.stringify(example)
console.log(exampleJSON)

// Parse the JSON string back to an object
const exampleParsed = JSON.parse(exampleJSON) as HospitalCase
console.log(exampleParsed)
```

[[Back to top]](#) [[Back to API list]](../README.md#api-endpoints) [[Back to Model list]](../README.md#models) [[Back to README]](../README.md)


