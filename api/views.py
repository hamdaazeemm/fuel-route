from django.shortcuts import render
import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from api.serializers import RouteRequestSerializer
from api.services import get_route

logger = logging.getLogger(__name__)


class RouteView(APIView):
    def post(self, request):
        serializer = RouteRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        start = [data['start_lng'], data['start_lat']]
        finish = [data['finish_lng'], data['finish_lat']]

        mpg = data.get('mpg')
        range_miles = data.get('range_miles')

        try:
            result = get_route(start, finish, vehicle_range_miles=range_miles, mpg=mpg)
        except Exception as e:
            logger.exception('Unhandled error while computing route')
            return Response({'error': 'Internal server error while computing route'}, status=status.HTTP_502_BAD_GATEWAY)

        if 'error' in result:
            return Response(result, status=status.HTTP_502_BAD_GATEWAY)

        return Response(result, status=status.HTTP_200_OK)
