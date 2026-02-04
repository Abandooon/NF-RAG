/* 
 * Project : BSW
 * Component: /TestIoHwAb/TestIoHwAb
 * Runnable : All Runnables in SwComponent
 *****************************************************************************
 * Tool Version: ISOLAR-A/B 7.0.1
 * Author: IQU1SGH
 * Date : Wed Aug 12 12:03:32 2020
 ****************************************************************************/

#include "Rte_TestIoHwAb.h"
#include "TestIoHwAb.h"

/*PROTECTED REGION ID(FileHeaderUserDefinedIncludes :RE_TestIoHwAb_func) ENABLED START */
/* Start of user defined includes  - Do not remove this comment */
/* End of user defined includes - Do not remove this comment */
/*PROTECTED REGION END */

/*PROTECTED REGION ID(FileHeaderUserDefinedConstants :RE_TestIoHwAb_func) ENABLED START */
/* Start of user defined constant definitions - Do not remove this comment */
/* End of user defined constant definitions - Do not remove this comment */
/*PROTECTED REGION END */

/*PROTECTED REGION ID(FileHeaderUserDefinedVariables :RE_TestIoHwAb_func) ENABLED START */
/* Start of user variable defintions - Do not remove this comment  */
/* End of user variable defintions - Do not remove this comment  */
/*PROTECTED REGION END */
#define TestIoHwAb_START_SEC_CODE                   
#include "TestIoHwAb_MemMap.h"
static boolean Dio_Level = 0;
static boolean Adc_StartMeasurment = TRUE;
FUNC (void, TestIoHwAb_CODE) RE_TestIoHwAb_func/* return value & FctID */
(
		void
)
{

//	uint8 ChannelId1;
//	uint8 Level2;
//	Std_ReturnType syncCall1;
//	uint8 ChannelId3;
//	uint8 Level4;
//	Std_ReturnType syncCall2;
//	uint8 ChannelId5;
//	uint8 Period6;
//	uint16 DutyCycle7;
//	Std_ReturnType syncCall3;
//	uint8 ChannelId8;
//	uint16 DutyCycle9;
//	Std_ReturnType syncCall4;
//	uint8 ChannelId10;
//	uint8 Period11;
//	uint16 DutyCycle12;
//	Std_ReturnType syncCall5;
//	uint8 ChannelId13;
//	boolean Mode14;
//	Std_ReturnType syncCall6;
//	uint8 AdcGroup15;
//	boolean Mode16;
//	Std_ReturnType syncCall7;
//	uint8 ChannelId17;
	uint16 RawValue18;
//	Std_ReturnType syncCall8;

	/* Local Data Declaration */

	/*PROTECTED REGION ID(UserVariables :RE_TestIoHwAb_func) ENABLED START */
	/* Start of user variable defintions - Do not remove this comment  */
	/* End of user variable defintions - Do not remove this comment  */
	/*PROTECTED REGION END */

	/*  -------------------------------------- Data Read -----------------------------------------  */

	/*  -------------------------------------- Server Call Point  --------------------------------  */
	Rte_Call_RPort_TestIoHwAb_Dio_WriteChannel_IoHwAB_Dio_WriteChannel(DIO_CHANNEL1, Dio_Level);
	Dio_Level = ~Dio_Level;

	if(Adc_StartMeasurment)
	{
		Rte_Call_RPort_TestIoHwAb_Adc_StartMeasurment_IoHwAb_Adc_StartMeasurment(ADC_GROUP_0,TRUE);
		Adc_StartMeasurment = FALSE;
	}
	Rte_Call_RPort_TestIoHwAb_Adc_GetRawValue_IoHwAb_Adc_GetRawValue(ADC_CHANNEL_0, &RawValue18);

//	syncCall1 = Rte_Call_RPort_TestIoHwAb_Dio_ReadChannel_IoHwAB_Dio_ReadChannel(ChannelId1,&Level2);
//
//	syncCall2 = Rte_Call_RPort_TestIoHwAb_Dio_WriteChannel_IoHwAB_Dio_WriteChannel(ChannelId3,Level4);
//
//	syncCall3 = Rte_Call_RPort_TestIoHwAb_Pwm_SetPeriodDutyCycle_IoHwAb_Pwm_SetPeriodDutyCycle(ChannelId5,Period6,DutyCycle7);
//
//	syncCall4 = Rte_Call_RPort_TestIoHwAb_Pwm_SetDutyCycle_IoHwAb_Pwm_SetDutyCycle(ChannelId8,DutyCycle9);
//
//	syncCall5 = Rte_Call_RPort_TestIoHwAb_Icu_GetPeriodDutyCycle_IoHwAb_Icu_GetPeriodDutyCycle(ChannelId10,&Period11,&DutyCycle12);
//
//	syncCall6 = Rte_Call_RPort_TestIoHwAb_Icu_StartMeasurment_IoHwAb_Icu_StartMeasurment(ChannelId13,Mode14);
//
//	syncCall7 = Rte_Call_RPort_TestIoHwAb_Adc_StartMeasurment_IoHwAb_Adc_StartMeasurment(AdcGroup15,Mode16);
//
//	syncCall8 = Rte_Call_RPort_TestIoHwAb_Adc_GetRawValue_IoHwAb_Adc_GetRawValue(ChannelId17,&RawValue18);

	/*  -------------------------------------- CDATA ---------------------------------------------  */

	/*  -------------------------------------- Data Write ----------------------------------------  */

	/*  -------------------------------------- Trigger Interface ---------------------------------  */

	/*  -------------------------------------- Mode Management -----------------------------------  */

	/*  -------------------------------------- Port Handling -------------------------------------  */

	/*  -------------------------------------- Exclusive Area ------------------------------------  */

	/*  -------------------------------------- Multiple Instantiation ----------------------------  */

	/*PROTECTED REGION ID(User Logic :RE_TestIoHwAb_func) ENABLED START */
	/* Start of user code - Do not remove this comment */
	/* End of user code - Do not remove this comment */
	/*PROTECTED REGION END */

}

#define TestIoHwAb_STOP_SEC_CODE                       
#include "TestIoHwAb_MemMap.h"
